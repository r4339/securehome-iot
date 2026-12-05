"""
Espace d'administration : pages et API réservées aux administrateurs.

Toutes les vérifications se font CÔTÉ SERVEUR, à chaque requête :
- permission RBAC (admin / super_admin) ;
- périmètre : un administrateur ne voit que les maisons pour lesquelles il possède
  une autorisation active ;
- l'approbation d'un administrateur exige e-mail ET téléphone vérifiés, une maison
  présente au registre, un justificatif examiné et la décision d'un vérificateur
  habilité (super-administrateur) différent du demandeur.
"""
import io
import json
import os
from datetime import datetime, timedelta, timezone

from flask import Blueprint, abort, current_app, g, jsonify, render_template, request, send_file

from . import crypto
from .auth import create_house_request, refresh_request_status
from .db import get_db, log_event, now_iso
from .mailer import send_email
from .security import ROLE_LABELS, client_ip, clean_text, has_permission, perm_role, permission_required

bp = Blueprint("admin", __name__)


def ok(**data):
    return jsonify({"ok": True, **data})


def fail(message, status=400):
    resp = jsonify({"ok": False, "error": message})
    resp.status_code = status
    return resp


def notifier():
    return current_app.extensions["notifier"]


def since(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).replace(microsecond=0).isoformat()


# ===================================================================== Pages
@bp.get("/admin")
@permission_required("users:manage")
def home():
    return render_template("admin_home.html", page="admin")


@bp.get("/admin/demandes")
@permission_required("requests:review")
def requests_page():
    return render_template("admin_requests.html", page="requests")


@bp.get("/admin/notifications")
@permission_required("notifications:view")
def notifications_page():
    return render_template("notifications.html", page="notifications")


# ===================================================================== Vue d'ensemble
@bp.get("/api/admin/overview")
@permission_required("users:manage")
def overview():
    db, me = get_db(), g.user
    marks = ",".join("?" * len(me["maisons"])) or "NULL"
    houses = db.execute(f"SELECT m.maison_id, m.libelle, m.adresse, m.titre_masque, m.statut_verification, am.type"
                        f" FROM maisons m JOIN autorisations_maison am ON am.maison_id=m.maison_id"
                        f" WHERE am.admin_id=? AND am.statut='active'", (me["id"],)).fetchall()
    pending_users = db.execute(
        f"SELECT COUNT(*) FROM utilisateurs WHERE statut='en_attente' AND email_verified=1"
        f" AND (maison_id IS NULL OR maison_id IN ({marks}))", me["maisons"]).fetchone()[0]
    data = {
        "houses": [dict(h) for h in houses],
        "pending_users": pending_users,
        "alerts_24h": db.execute("SELECT COUNT(*) FROM events WHERE severity IN ('suspect','denied') AND acknowledged=0"
                                 " AND ts>=?", (since(hours=24),)).fetchone()[0],
        "notifications_24h": {r["statut"]: r["c"] for r in db.execute(
            "SELECT statut, COUNT(*) c FROM notifications WHERE ts>=? AND (admin_id=? OR ?) GROUP BY statut",
            (since(hours=24), me["id"], 1 if has_permission(me, "admins:manage") else 0))},
        "whatsapp_provider": notifier().provider_name,
        "my_requests": [dict(r) for r in db.execute(
            "SELECT d.demande_id, d.statut, d.type_demande, d.motif, d.date_creation, m.libelle FROM demandes_admin d"
            " LEFT JOIN maisons m ON m.maison_id=d.maison_id WHERE d.admin_id=? ORDER BY d.demande_id DESC LIMIT 10",
            (me["id"],))],
    }
    if has_permission(me, "requests:review"):
        data["requests_to_review"] = db.execute(
            "SELECT COUNT(*) FROM demandes_admin WHERE statut IN ('a_examiner','suspendue')").fetchone()[0]
    return ok(**data, niveau=me["niveau"], role_label=ROLE_LABELS[perm_role(me)])


# ===================================================================== Demandes administrateur
def _request_row(db, r, full=False):
    a = db.execute("SELECT * FROM administrateurs WHERE admin_id=?", (r["admin_id"],)).fetchone()
    m = db.execute("SELECT * FROM maisons WHERE maison_id=?", (r["maison_id"],)).fetchone() if r["maison_id"] else None
    owner = None
    if m and m["proprietaire_id"]:
        o = db.execute("SELECT a.prenom, a.nom, a.email FROM proprietaires p JOIN administrateurs a ON a.admin_id=p.admin_id"
                       " WHERE p.proprietaire_id=?", (m["proprietaire_id"],)).fetchone()
        owner = f"{o['prenom']} {o['nom']} ({o['email']})" if o else None
    titre = crypto.decrypt(r["titre_chiffre"]) or "?"
    d = {"demande_id": r["demande_id"], "statut": r["statut"], "type_demande": r["type_demande"], "motif": r["motif"],
         "date_creation": r["date_creation"], "date_decision": r["date_decision"],
         "controles": json.loads(r["controles"] or "{}"),
         "demandeur": {"admin_id": a["admin_id"], "nom": a["nom"], "prenom": a["prenom"], "email": a["email"],
                       "telephone": a["telephone"] if full else crypto.mask_phone(a["telephone"]),
                       "email_verified": bool(a["email_verified"]), "telephone_verified": bool(a["telephone_verified"]),
                       "statut": a["statut"]},
         "maison": {"maison_id": m["maison_id"], "libelle": m["libelle"], "adresse": m["adresse"] if full else None,
                    "statut": m["statut_verification"], "proprietaire": owner} if m else None,
         "titre_foncier": titre if full else crypto.mask_titre(titre),
         "document": {"nom": r["document_nom"], "type": r["document_type"]} if r["document_fichier"] else None}
    if r["examinee_par"]:
        e = db.execute("SELECT email FROM administrateurs WHERE admin_id=?", (r["examinee_par"],)).fetchone()
        d["examinee_par"] = e["email"] if e else None
    return d


@bp.get("/api/admin/demandes")
@permission_required("requests:review")
def list_requests():
    db = get_db()
    statut = request.args.get("statut", "")
    q = "SELECT * FROM demandes_admin"
    params = []
    if statut in ("en_attente", "a_examiner", "approuvee", "rejetee", "suspendue"):
        q += " WHERE statut=?"
        params.append(statut)
    rows = db.execute(q + " ORDER BY CASE statut WHEN 'a_examiner' THEN 0 WHEN 'suspendue' THEN 1 WHEN 'en_attente'"
                          " THEN 2 ELSE 3 END, demande_id DESC LIMIT 200", params).fetchall()
    return ok(items=[_request_row(db, r) for r in rows])


@bp.get("/api/admin/demandes/<int:rid>")
@permission_required("requests:review")
def get_request(rid):
    db = get_db()
    r = db.execute("SELECT * FROM demandes_admin WHERE demande_id=?", (rid,)).fetchone()
    if r is None:
        return fail("Demande introuvable.", 404)
    # Accès aux données sensibles (titre foncier en clair) : journalisé
    log_event(db, "admin", f"Consultation de la demande n°{rid} (données de propriété)", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok(item=_request_row(db, r, full=True))


@bp.get("/admin/demandes/<int:rid>/document")
@permission_required("requests:review")
def request_document(rid):
    db = get_db()
    r = db.execute("SELECT document_fichier, document_nom, document_type FROM demandes_admin WHERE demande_id=?",
                   (rid,)).fetchone()
    if r is None or not r["document_fichier"]:
        abort(404)
    path = os.path.join(current_app.config["UPLOAD_DIR"], os.path.basename(r["document_fichier"]))
    if not os.path.isfile(path):
        abort(404)
    with open(path, "rb") as fh:
        data = crypto.decrypt_bytes(fh.read())
    if data is None:
        abort(500)
    log_event(db, "admin", f"Ouverture du justificatif de la demande n°{rid}", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    resp = send_file(io.BytesIO(data), mimetype=r["document_type"], download_name=r["document_nom"], as_attachment=False)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; object-src 'self'"
    return resp


@bp.post("/api/admin/demandes/<int:rid>/decision")
@permission_required("requests:review")
def decide_request(rid):
    db, me = get_db(), g.user
    body = request.get_json(silent=True) or {}
    decision = body.get("decision")
    motif = clean_text(body.get("motif"), 300)
    r = db.execute("SELECT * FROM demandes_admin WHERE demande_id=?", (rid,)).fetchone()
    if r is None:
        return fail("Demande introuvable.", 404)
    if decision not in ("approve", "reject", "suspend"):
        return fail("Décision invalide.")
    if r["admin_id"] == me["id"]:
        return fail("Vous ne pouvez pas statuer sur votre propre demande.", 403)
    if r["statut"] in ("approuvee", "rejetee"):
        return fail("Cette demande a déjà été tranchée.", 409)
    a = db.execute("SELECT * FROM administrateurs WHERE admin_id=?", (r["admin_id"],)).fetchone()

    if decision == "approve":
        # Toutes les conditions d'activation sont revérifiées ici, côté serveur
        problems = []
        if not a["email_verified"]:
            problems.append("adresse e-mail non vérifiée")
        if not a["telephone_verified"]:
            problems.append("téléphone non vérifié")
        m = db.execute("SELECT * FROM maisons WHERE maison_id=?", (r["maison_id"],)).fetchone() if r["maison_id"] else None
        if m is None:
            problems.append("maison absente du registre")
        elif m["statut_verification"] == "suspendue":
            problems.append("maison suspendue")
        if not r["document_fichier"]:
            problems.append("aucun justificatif")
        if body.get("document_verifie") is not True:
            problems.append("le justificatif doit être examiné et confirmé")
        if len(motif) < 5:
            problems.append("indiquez la référence du contrôle effectué (5 caractères min.)")
        if a["statut"] in ("suspendu", "refuse"):
            problems.append(f"compte {a['statut']}")
        if problems:
            return fail("Approbation impossible : " + " ; ".join(problems) + ".", 409)
        ts = now_iso()
        if r["type_demande"] == "proprietaire":
            if m["proprietaire_id"]:
                current = db.execute("SELECT admin_id FROM proprietaires WHERE proprietaire_id=?",
                                     (m["proprietaire_id"],)).fetchone()
                if current and current["admin_id"] != a["admin_id"] and body.get("transfert_propriete") is not True:
                    return fail("Cette maison a déjà un propriétaire vérifié. Cochez « transfert de propriété "
                                "vérifié » si le justificatif l'établit.", 409)
            db.execute("INSERT OR IGNORE INTO proprietaires (admin_id, date_verification, verifie_par) VALUES (?,?,?)",
                       (a["admin_id"], ts, me["id"]))
            pid = db.execute("SELECT proprietaire_id FROM proprietaires WHERE admin_id=?", (a["admin_id"],)).fetchone()[0]
            db.execute("UPDATE maisons SET proprietaire_id=?, statut_verification='verifiee' WHERE maison_id=?",
                       (pid, m["maison_id"]))
        db.execute("INSERT INTO autorisations_maison (admin_id, maison_id, type, statut, accordee_par, date_octroi)"
                   " VALUES (?,?,?, 'active', ?, ?) ON CONFLICT(admin_id, maison_id) DO UPDATE SET statut='active',"
                   " type=excluded.type, accordee_par=excluded.accordee_par, date_octroi=excluded.date_octroi",
                   (a["admin_id"], m["maison_id"], r["type_demande"], me["id"], ts))
        db.execute("UPDATE administrateurs SET statut='actif' WHERE admin_id=? AND statut='en_attente'", (a["admin_id"],))
        new_status, label = "approuvee", "approuvée"
    elif decision == "reject":
        if len(motif) < 5:
            return fail("Indiquez le motif du refus.")
        new_status, label = "rejetee", "refusée"
        # Compte jamais activé + aucune autre demande en cours → refusé
        if a["statut"] == "en_attente" and not db.execute(
                "SELECT 1 FROM demandes_admin WHERE admin_id=? AND demande_id<>? AND statut IN ('en_attente','a_examiner','suspendue','approuvee')",
                (a["admin_id"], rid)).fetchone():
            db.execute("UPDATE administrateurs SET statut='refuse' WHERE admin_id=?", (a["admin_id"],))
    else:
        if len(motif) < 5:
            return fail("Indiquez le motif de la suspension (pièce manquante, incohérence…).")
        new_status, label = "suspendue", "suspendue (complément requis)"

    db.execute("UPDATE demandes_admin SET statut=?, motif=?, examinee_par=?, date_decision=? WHERE demande_id=?",
               (new_status, motif or r["motif"], me["id"], now_iso(), rid))
    db.commit()
    log_event(db, "admin", f"Demande administrateur n°{rid} {label} ({a['email']})", "authorized", "normal",
              username=me["username"], ip=client_ip(), details={"motif": motif})
    send_email(db, a["email"], f"SecureHome — votre demande a été {label}",
               f"Bonjour {a['prenom']},\n\nVotre demande d'administration de maison a été {label}."
               + (f"\nMotif / référence : {motif}" if motif else "")
               + ("\n\nVous pouvez maintenant vous connecter à votre espace d'administration." if new_status == "approuvee" else ""))
    return ok(statut=new_status)


# ===================================================================== Registre des maisons
@bp.get("/api/admin/maisons")
@permission_required("houses:manage")
def list_houses():
    db = get_db()
    rows = db.execute(
        "SELECT m.*, (SELECT a.prenom || ' ' || a.nom FROM proprietaires p JOIN administrateurs a ON a.admin_id=p.admin_id"
        " WHERE p.proprietaire_id=m.proprietaire_id) AS proprietaire,"
        " (SELECT COUNT(*) FROM autorisations_maison am WHERE am.maison_id=m.maison_id AND am.statut='active') AS nb_admins,"
        " (SELECT COUNT(*) FROM utilisateurs u WHERE u.maison_id=m.maison_id AND u.statut='actif') AS nb_users,"
        " (SELECT COUNT(*) FROM devices d WHERE d.maison_id=m.maison_id) AS nb_devices"
        " FROM maisons m ORDER BY m.maison_id").fetchall()
    return ok(items=[{k: r[k] for k in ("maison_id", "libelle", "adresse", "titre_masque", "statut_verification",
                                        "date_creation", "proprietaire", "nb_admins", "nb_users", "nb_devices")} for r in rows])


@bp.post("/api/admin/maisons")
@permission_required("houses:manage")
def add_house():
    """Ajout au registre (ex. import du cadastre). Le titre n'est jamais stocké en clair."""
    db = get_db()
    body = request.get_json(silent=True) or {}
    libelle, adresse = clean_text(body.get("libelle"), 80), clean_text(body.get("adresse"), 160)
    titre = crypto.normalize_titre(body.get("titre_foncier", ""))
    if len(libelle) < 3 or len(adresse) < 5:
        return fail("Libellé (3 car. min.) et adresse (5 car. min.) obligatoires.")
    if not crypto.valid_titre(titre):
        return fail("Numéro de titre foncier invalide.")
    if db.execute("SELECT 1 FROM maisons WHERE titre_index=?", (crypto.titre_index(titre),)).fetchone():
        return fail("Ce titre foncier est déjà enregistré.", 409)
    db.execute("INSERT INTO maisons (libelle, adresse, titre_index, titre_chiffre, titre_masque, statut_verification,"
               " date_creation) VALUES (?,?,?,?,?, 'non_verifiee', ?)",
               (libelle, adresse, crypto.titre_index(titre), crypto.encrypt(titre), crypto.mask_titre(titre), now_iso()))
    db.commit()
    log_event(db, "admin", f"Maison ajoutée au registre : {libelle} ({crypto.mask_titre(titre)})", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok()


@bp.put("/api/admin/maisons/<int:mid>")
@permission_required("houses:manage")
def update_house(mid):
    db = get_db()
    body = request.get_json(silent=True) or {}
    if body.get("esp32") is True:
        # Rattache l'ESP32 (tous ses dispositifs) à cette maison : seuls ses administrateurs
        # autorisés et ses utilisateurs y auront accès. Réservé au super-administrateur.
        m = db.execute("SELECT libelle, statut_verification FROM maisons WHERE maison_id=?", (mid,)).fetchone()
        if m is None:
            return fail("Maison introuvable.", 404)
        if m["statut_verification"] != "verifiee":
            return fail("L'ESP32 ne peut être rattaché qu'à une maison vérifiée (propriétaire approuvé).", 409)
        db.execute("UPDATE devices SET maison_id=?", (mid,))
        db.commit()
        log_event(db, "admin", f"ESP32 et ses dispositifs rattachés à la maison « {m['libelle']} »", "authorized",
                  "normal", username=g.user["username"], ip=client_ip())
        return ok()
    statut = body.get("statut")
    if statut not in ("verifiee", "suspendue", "non_verifiee"):
        return fail("Statut invalide.")
    if statut == "verifiee" and not db.execute("SELECT proprietaire_id FROM maisons WHERE maison_id=?", (mid,)).fetchone()[0]:
        return fail("Une maison n'est « vérifiée » qu'avec un propriétaire vérifié (via une demande approuvée).", 409)
    db.execute("UPDATE maisons SET statut_verification=? WHERE maison_id=?", (statut, mid))
    db.commit()
    log_event(db, "admin", f"Maison n°{mid} : statut « {statut} »", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok()


# ===================================================================== Administrateurs
@bp.get("/api/admin/admins")
@permission_required("admins:manage")
def list_admins():
    db = get_db()
    rows = db.execute("SELECT * FROM administrateurs ORDER BY CASE statut WHEN 'actif' THEN 0 ELSE 1 END, admin_id").fetchall()
    items = []
    for a in rows:
        houses = [dict(h) for h in db.execute(
            "SELECT m.libelle, am.type FROM autorisations_maison am JOIN maisons m ON m.maison_id=am.maison_id"
            " WHERE am.admin_id=? AND am.statut='active'", (a["admin_id"],))]
        items.append({"admin_id": a["admin_id"], "nom": a["nom"], "prenom": a["prenom"], "email": a["email"],
                      "telephone": crypto.mask_phone(a["telephone"]), "email_verified": bool(a["email_verified"]),
                      "telephone_verified": bool(a["telephone_verified"]), "statut": a["statut"], "niveau": a["niveau"],
                      "date_creation": a["date_creation"], "last_login": a["last_login"], "maisons": houses,
                      "locked": bool(a["locked_until"] and a["locked_until"] > now_iso()), "is_me": a["admin_id"] == g.user["id"]})
    return ok(items=items)


@bp.put("/api/admin/admins/<int:aid>")
@permission_required("admins:manage")
def update_admin(aid):
    db, me = get_db(), g.user
    body = request.get_json(silent=True) or {}
    a = db.execute("SELECT * FROM administrateurs WHERE admin_id=?", (aid,)).fetchone()
    if a is None:
        return fail("Administrateur introuvable.", 404)
    if aid == me["id"]:
        return fail("Vous ne pouvez pas modifier votre propre statut.", 403)
    changes = []
    if "statut" in body:
        if body["statut"] not in ("actif", "suspendu"):
            return fail("Statut invalide.")
        if body["statut"] == "actif":
            if not (a["email_verified"] and a["telephone_verified"]):
                return fail("Réactivation impossible : e-mail et téléphone doivent être vérifiés.", 409)
            if not db.execute("SELECT 1 FROM autorisations_maison WHERE admin_id=? AND statut='active'", (aid,)).fetchone() \
                    and a["niveau"] != "super_admin":
                return fail("Réactivation impossible : aucune autorisation de maison approuvée.", 409)
        db.execute("UPDATE administrateurs SET statut=? WHERE admin_id=?", (body["statut"], aid))
        changes.append(body["statut"])
    if body.get("unlock"):
        db.execute("UPDATE administrateurs SET locked_until=NULL, failed_attempts=0 WHERE admin_id=?", (aid,))
        changes.append("déverrouillé")
    if db.execute("SELECT COUNT(*) FROM administrateurs WHERE niveau='super_admin' AND statut='actif'").fetchone()[0] == 0:
        db.rollback()
        return fail("Il doit rester au moins un super-administrateur actif.")
    db.commit()
    log_event(db, "admin", f"Administrateur {a['email']} : {', '.join(changes) or 'aucun changement'}", "authorized",
              "normal", username=me["username"], ip=client_ip())
    return ok()


# ===================================================================== Notifications WhatsApp
@bp.get("/api/admin/notifications")
@permission_required("notifications:view")
def list_notifications():
    db, me = get_db(), g.user
    see_all = has_permission(me, "alerts:configure")
    q = ("SELECT n.id, n.ts, n.alert_type, n.gravite, n.device_key, n.description, n.destinataire, n.fournisseur, n.canal,"
         " n.statut, n.tentatives, n.erreur, n.envoyee_le, r.libelle, a.email AS admin_email"
         " FROM notifications n JOIN regles_alerte r ON r.alert_type=n.alert_type"
         " JOIN administrateurs a ON a.admin_id=n.admin_id")
    params = []
    if not see_all:
        q += " WHERE n.admin_id=?"
        params.append(me["id"])
    rows = db.execute(q + " ORDER BY n.id DESC LIMIT 200", params).fetchall()
    rules = [dict(r) for r in db.execute("SELECT * FROM regles_alerte ORDER BY alert_type")]
    params_ = {r["cle"]: r["valeur"] for r in db.execute("SELECT * FROM parametres")}
    a = db.execute("SELECT telephone, telephone_verified, whatsapp_alertes, email, email_verified, email_alertes"
                   " FROM administrateurs WHERE admin_id=?", (me["id"],)).fetchone()
    return ok(items=[dict(r) for r in rows], rules=rules, params=params_, can_configure=see_all,
              provider=notifier().provider_name, provider_error=notifier().provider_error,
              channels=notifier().channels, smtp_ready=notifier().smtp_ready,
              me={"telephone": crypto.mask_phone(a["telephone"]), "telephone_verified": bool(a["telephone_verified"]),
                  "whatsapp_alertes": bool(a["whatsapp_alertes"]), "email": crypto.mask_email(a["email"]),
                  "email_verified": bool(a["email_verified"]), "email_alertes": bool(a["email_alertes"])})


@bp.put("/api/admin/notifications/rules")
@permission_required("alerts:configure")
def update_rules():
    db = get_db()
    body = request.get_json(silent=True) or {}
    for r in body.get("rules", []):
        if not isinstance(r, dict):
            continue
        t, wa, delai = r.get("alert_type"), r.get("whatsapp"), r.get("delai_min")
        if not isinstance(wa, bool) or not isinstance(delai, int) or not 1 <= delai <= 1440:
            return fail("Règle invalide (délai entre 1 et 1440 min).")
        db.execute("UPDATE regles_alerte SET whatsapp=?, delai_min=? WHERE alert_type=?", (1 if wa else 0, delai, t))
    p = body.get("params", {})
    if p:
        if p.get("gravite_minimale") not in ("faible", "moyen", "critique"):
            return fail("Gravité minimale invalide.")
        try:
            cap = int(p.get("max_par_heure"))
        except (TypeError, ValueError):
            return fail("Plafond horaire invalide.")
        if not 1 <= cap <= 100:
            return fail("Plafond horaire entre 1 et 100.")
        db.execute("UPDATE parametres SET valeur=? WHERE cle='gravite_minimale'", (p["gravite_minimale"],))
        db.execute("UPDATE parametres SET valeur=? WHERE cle='max_par_heure'", (str(cap),))
    db.commit()
    log_event(db, "admin", "Règles d'alerte WhatsApp modifiées", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok()


@bp.post("/api/admin/notifications/test")
@permission_required("notifications:view")
def test_notification():
    db = get_db()
    n = notifier().send_test(db, g.user["id"])
    if not n:
        return fail("Aucun envoi : activez les alertes (e-mail ou WhatsApp) dans « Mon compte » et vérifiez vos coordonnées.", 409)
    return ok(count=n)


@bp.put("/api/me/whatsapp")
@permission_required("alerts:receive")
def toggle_my_whatsapp():
    """Préférences d'alerte de l'administrateur connecté : {"enabled": bool, "canal": "whatsapp" | "email"}."""
    db = get_db()
    body = request.get_json(silent=True) or {}
    on, canal = body.get("enabled"), body.get("canal", "whatsapp")
    if not isinstance(on, bool) or canal not in ("whatsapp", "email"):
        return fail("Valeur invalide.")
    col = "whatsapp_alertes" if canal == "whatsapp" else "email_alertes"
    db.execute(f"UPDATE administrateurs SET {col}=? WHERE admin_id=?", (1 if on else 0, g.user["id"]))
    db.commit()
    log_event(db, "admin", f"Alertes {'WhatsApp' if canal == 'whatsapp' else 'e-mail'} {'activées' if on else 'désactivées'}",
              "authorized", "normal", username=g.user["username"], ip=client_ip())
    return ok()


@bp.post("/api/me/demandes")
@permission_required("houses:request")
def request_new_house():
    """Un administrateur actif demande l'administration d'une AUTRE maison (même processus de vérification)."""
    db = get_db()
    try:
        _rid, statut = create_house_request(db, g.user["id"], request.form.get("titre_foncier", ""),
                                            request.form.get("type_demande", ""), request.files.get("justificatif"))
    except ValueError as e:
        return fail(str(e))
    refresh_request_status(db, g.user["id"])
    log_event(db, "admin", f"Demande d'administration d'une nouvelle maison ({statut})", "info", "normal",
              username=g.user["username"], ip=client_ip())
    return ok(statut=statut)
