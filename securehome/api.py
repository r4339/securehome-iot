"""
API REST JSON de la plateforme.

Chaque route est protégée côté serveur :
  - @permission_required → session valide + permission RBAC (sinon 401/403 journalisé)
  - CSRF vérifié globalement pour POST/PUT/DELETE (voir security.verify_csrf)
  - Entrées validées (listes blanches, tailles, formats)
"""
import csv
import io
import json
from datetime import datetime, timedelta, timezone

from flask import Blueprint, Response, current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from .crypto import mask_phone
from .db import get_db, log_event, now_iso
from .devices import ACTIONS
from .security import (PERMISSIONS, ROLE_LABELS, clean_text, client_ip, has_permission, password_policy_errors,
                       perm_role, permission_required, verify_payload)

bp = Blueprint("api", __name__, url_prefix="/api")


def hub():
    return current_app.extensions["device_hub"]


def ok(**data):
    return jsonify({"ok": True, **data})


def fail(message, status=400):
    resp = jsonify({"ok": False, "error": message})
    resp.status_code = status
    return resp


def my_devices(db):
    """Dispositifs des maisons auxquelles le compte a accès (périmètre vérifié côté serveur)."""
    return [d for d in hub().snapshot(db) if d["maison_id"] in g.user["maisons"]]


def since(**delta) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# Session / profil
# ---------------------------------------------------------------------------
@bp.get("/me")
@permission_required("dashboard:view")
def me():
    u = g.user
    db = get_db()
    houses = [dict(h) for h in db.execute(
        f"SELECT maison_id, libelle, adresse, titre_masque FROM maisons WHERE maison_id IN ({','.join('?' * len(u['maisons'])) or 'NULL'})",
        u["maisons"])]
    if u["role"] == "admin":
        r = db.execute("SELECT email_verified, telephone_verified, date_creation, last_login, whatsapp_alertes,"
                       " email_alertes FROM administrateurs WHERE admin_id=?", (u["id"],)).fetchone()
    else:
        r = db.execute("SELECT email_verified, 0 AS telephone_verified, date_creation, last_login, 0 AS whatsapp_alertes,"
                       " 0 AS email_alertes FROM utilisateurs WHERE user_id=?", (u["id"],)).fetchone()
    return ok(user={"email": u["email"], "nom": u["nom"], "prenom": u["prenom"], "full_name": u["full_name"],
                    "telephone": mask_phone(u["telephone"]) if u["telephone"] else None,
                    "role": u["role"], "role_label": ROLE_LABELS[perm_role(u)], "niveau": u["niveau"],
                    "email_verified": bool(r["email_verified"]), "telephone_verified": bool(r["telephone_verified"]),
                    "whatsapp_alertes": bool(r["whatsapp_alertes"]), "email_alertes": bool(r["email_alertes"]),
                    "date_creation": r["date_creation"], "last_login": r["last_login"], "maisons": houses,
                    "permissions": sorted(PERMISSIONS[perm_role(u)])})


@bp.put("/me/password")
@permission_required("account:self")
def change_password():
    db, u = get_db(), g.user
    body = request.get_json(silent=True) or {}
    table, idcol = ("administrateurs", "admin_id") if u["role"] == "admin" else ("utilisateurs", "user_id")
    row = db.execute(f"SELECT password_hash FROM {table} WHERE {idcol}=?", (u["id"],)).fetchone()
    if not check_password_hash(row["password_hash"], str(body.get("current", ""))[:128]):
        log_event(db, "auth", "Changement de mot de passe refusé (mot de passe actuel incorrect)", "denied", "suspect",
                  username=u["username"], ip=client_ip())
        return fail("Mot de passe actuel incorrect.", 403)
    new = str(body.get("new", ""))[:128]
    errs = password_policy_errors(new)
    if errs:
        return fail("Mot de passe trop faible : " + ", ".join(errs) + ".")
    if new != body.get("confirm"):
        return fail("Les deux mots de passe ne correspondent pas.")
    db.execute(f"UPDATE {table} SET password_hash=? WHERE {idcol}=?", (generate_password_hash(new), u["id"]))
    db.commit()
    log_event(db, "auth", "Mot de passe modifié", "authorized", "normal", username=u["username"], ip=client_ip())
    return ok()


# ---------------------------------------------------------------------------
# Tableau de bord
# ---------------------------------------------------------------------------
def security_posture(db, devices):
    """Calcule un score de sécurité global (0-100) et ses facteurs."""
    factors = []
    score = 100
    denied = db.execute("SELECT COUNT(*) FROM events WHERE severity='denied' AND acknowledged=0 AND ts>=?",
                        (since(hours=24),)).fetchone()[0]
    suspect = db.execute("SELECT COUNT(*) FROM events WHERE severity='suspect' AND acknowledged=0 AND ts>=?",
                         (since(hours=24),)).fetchone()[0]
    locked = db.execute("SELECT (SELECT COUNT(*) FROM administrateurs WHERE locked_until > ?)"
                        " + (SELECT COUNT(*) FROM utilisateurs WHERE locked_until > ?)", (now_iso(), now_iso())).fetchone()[0]
    offline = sum(1 for d in devices if not d["online"])
    if denied:
        score -= min(25, denied * 3)
        factors.append(f"{denied} accès refusé(s) non traité(s)")
    if suspect:
        score -= min(30, suspect * 5)
        factors.append(f"{suspect} événement(s) suspect(s)")
    if locked:
        score -= 10
        factors.append(f"{locked} compte(s) verrouillé(s)")
    if offline:
        score -= min(20, offline * 5)
        factors.append(f"{offline} dispositif(s) hors ligne")
    if current_app.config["DEVICE_HMAC_KEY"].startswith("change-me"):
        score -= 5
        factors.append("Clé HMAC par défaut (à changer en production)")
    score = max(0, score)
    level = "secure" if score >= 80 else "warning" if score >= 50 else "critical"
    label = {"secure": "Sécurisé", "warning": "Vigilance", "critical": "Critique"}[level]
    return {"score": score, "level": level, "label": label, "factors": factors,
            "alerts": denied + suspect}


@bp.get("/dashboard")
@permission_required("dashboard:view")
def dashboard():
    db = get_db()
    devices = my_devices(db)
    dht = next((d for d in devices if d["key"] == "dht11"), None)
    last = db.execute("SELECT ts, username, device_key, action, result, severity FROM events "
                      "ORDER BY id DESC LIMIT 1").fetchone()
    recent = db.execute("SELECT ts, username, device_key, category, action, result, severity FROM events "
                        "ORDER BY id DESC LIMIT 6").fetchall()
    return ok(
        devices_total=len(devices),
        devices_online=sum(1 for d in devices if d["online"]),
        security=security_posture(db, devices),
        sensor={"temperature": dht["state"].get("temperature") if dht and dht["online"] else None,
                "humidity": dht["state"].get("humidity") if dht and dht["online"] else None,
                "online": bool(dht and dht["online"]), "last_seen": dht["last_seen"] if dht else None},
        last_activity=dict(last) if last else None,
        recent=[dict(r) for r in recent],
        devices=[{"key": d["key"], "name": d["name"], "online": d["online"], "state": d["state"]}
                 for d in devices],
        simulation=hub().simulation,
    )


@bp.get("/readings")
@permission_required("dashboard:view")
def readings():
    window = request.args.get("range", "1h")
    delta = {"15m": {"minutes": 15}, "1h": {"hours": 1}, "6h": {"hours": 6}, "24h": {"hours": 24}}.get(window)
    if delta is None:
        return fail("Plage invalide.")
    if not any(d["key"] == "dht11" for d in my_devices(get_db())):
        return ok(points=[], simulated=hub().simulation)
    rows = get_db().execute("SELECT ts, temperature, humidity FROM sensor_readings WHERE ts>=? ORDER BY ts",
                            (since(**delta),)).fetchall()
    # Sous-échantillonnage pour garder des graphiques fluides (≤ 180 points)
    step = max(1, len(rows) // 180)
    pts = [dict(r) for r in rows[::step]]
    return ok(points=pts, simulated=hub().simulation)


# ---------------------------------------------------------------------------
# Dispositifs
# ---------------------------------------------------------------------------
@bp.get("/devices")
@permission_required("devices:view")
def devices():
    items = my_devices(get_db())
    for d in items:
        d["can_control"] = bool(d["actions"]) and has_permission(g.user, f"devices:control:{d['key']}")
    return ok(devices=items, transport=hub().transport_status(), world=hub().world_state())


@bp.post("/devices/<key>/command")
@permission_required("devices:view")
def device_command(key):
    db = get_db()
    user = g.user["username"]
    # 1) Dispositif connu et pilotable ?
    if key not in ACTIONS:
        log_event(db, "command", f"Commande vers dispositif inconnu/non pilotable '{clean_text(key, 20)}'",
                  "denied", "suspect", username=user, ip=client_ip())
        return fail("Dispositif inconnu ou non pilotable.", 404)
    # 2) RBAC : permission spécifique au dispositif
    if not has_permission(g.user, f"devices:control:{key}"):
        log_event(db, "command", f"Commande refusée (droits insuffisants) → {key}", "denied", "denied",
                  username=user, device_key=key, ip=client_ip())
        return fail("Votre rôle ne permet pas de piloter ce dispositif.", 403)
    # 3) Validation de l'action (liste blanche)
    body = request.get_json(silent=True) or {}
    action = body.get("action")
    if not isinstance(action, str) or action not in ACTIONS[key]:
        log_event(db, "command", "Action invalide rejetée", "denied", "suspect", username=user,
                  device_key=key, ip=client_ip(), details={"action": str(action)[:30]})
        return fail("Action non autorisée pour ce dispositif.")
    # 4) Le dispositif doit être confirmé en ligne
    dev = next((d for d in hub().snapshot(db) if d["key"] == key), None)
    if dev and dev["maison_id"] not in g.user["maisons"]:
        log_event(db, "command", f"Commande refusée : maison non autorisée → {key}", "denied", "denied",
                  username=user, device_key=key, ip=client_ip())
        return fail("Vous n'avez pas d'autorisation sur la maison de ce dispositif.", 403)
    if not dev or not dev["online"]:
        log_event(db, "command", "Commande non envoyée : dispositif hors ligne", "denied", "normal",
                  username=user, device_key=key, ip=client_ip())
        return fail("Dispositif non connecté : la commande n'a pas été envoyée.", 409)
    if dev["pending"]:
        return fail("Une commande est déjà en attente de confirmation sur ce dispositif.", 409)
    cmd = hub().send_command(user, key, action, client_ip())
    return ok(command=cmd)


@bp.get("/commands/<int:cmd_id>")
@permission_required("devices:view")
def command_status(cmd_id):
    st = hub().command_status(get_db(), cmd_id)
    return ok(command=st) if st else fail("Commande introuvable.", 404)


@bp.post("/devices/ingest")
def device_ingest():
    """
    Ingestion HTTP pour Node-RED / ESP32 (alternative à MQTT).
    Authentifiée par signature HMAC (pas de session) — tout message non signé est rejeté.
    """
    msg = request.get_json(silent=True)
    if not isinstance(msg, dict):
        return fail("JSON attendu.")
    valid, reason = verify_payload(dict(msg), current_app.config["DEVICE_HMAC_KEY"],
                                   current_app.config["HMAC_MAX_SKEW"])
    if not valid:
        log_event(get_db(), "security", f"Ingestion rejetée : {reason}", "denied", "suspect", ip=client_ip())
        return fail("Signature invalide.", 401)
    # Signature déjà vérifiée (et nonce consommé) : on transmet au point d'entrée unique du hub.
    hub().handle_device_message(msg, verified=True)
    return ok()


# ---------------------------------------------------------------------------
# Centre de sécurité
# ---------------------------------------------------------------------------
@bp.get("/security")
@permission_required("security:view")
def security_center():
    db = get_db()
    devices = my_devices(db)
    day = since(hours=24)
    att = db.execute("SELECT SUM(success), SUM(1-success), COUNT(DISTINCT ip) FROM login_attempts WHERE ts>=?",
                     (day,)).fetchone()
    attempts = db.execute("SELECT ts, username, ip, success, reason FROM login_attempts ORDER BY id DESC LIMIT 12"
                          ).fetchall()
    alerts = db.execute("SELECT id, ts, username, device_key, category, action, result, severity, ip, details "
                        "FROM events WHERE severity IN ('suspect','denied') AND acknowledged=0 "
                        "ORDER BY id DESC LIMIT 30").fetchall()
    cmds = db.execute("SELECT id, ts, username, device_key, action, status, acked_at FROM commands "
                      "ORDER BY id DESC LIMIT 12").fetchall()
    cmd_stats = db.execute("SELECT status, COUNT(*) c FROM commands WHERE ts>=? GROUP BY status", (day,)).fetchall()
    by_sev = db.execute("SELECT severity, COUNT(*) c FROM events WHERE ts>=? GROUP BY severity", (day,)).fetchall()
    # Histogramme horaire des accès autorisés / refusés sur 12 h
    hourly = db.execute(
        "SELECT substr(ts,1,13) h, SUM(result='authorized') a, SUM(result='denied') d FROM events "
        "WHERE ts>=? GROUP BY h ORDER BY h", (since(hours=12),)).fetchall()
    sessions = db.execute("SELECT email AS username, 'admin' AS role, last_login, locked_until, failed_attempts"
                          " FROM administrateurs WHERE statut='actif' UNION ALL SELECT email, 'user', last_login,"
                          " locked_until, failed_attempts FROM utilisateurs WHERE statut='actif' ORDER BY 1").fetchall()
    return ok(
        posture=security_posture(db, devices),
        auth={"method": "Session serveur + mot de passe haché (scrypt)", "rbac": True, "csrf": True,
              "idle_timeout_min": current_app.config["SESSION_IDLE_TIMEOUT"] // 60,
              "lockout": f"{current_app.config['MAX_FAILED_LOGINS']} échecs → {current_app.config['LOCKOUT_MINUTES']} min",
              "accounts": [dict(s) | {"locked": bool(s["locked_until"] and s["locked_until"] > now_iso())}
                           for s in sessions]},
        attempts_stats={"success": att[0] or 0, "failed": att[1] or 0, "ips": att[2] or 0},
        attempts=[dict(a) for a in attempts],
        alerts=[dict(a) for a in alerts],
        commands=[dict(c) for c in cmds],
        command_stats={r["status"]: r["c"] for r in cmd_stats},
        severity_stats={r["severity"]: r["c"] for r in by_sev},
        hourly=[dict(h) for h in hourly],
        mqtt=hub().transport_status(),
        protection=[{"key": d["key"], "name": d["name"], "online": d["online"], "signed": d["protected"],
                     "acl": "admin" if d["key"] in ("door", "buzzer") else ("admin + user" if d["key"] in ("led", "led2") else "lecture"),
                     "simulated": d["simulated"]} for d in devices],
        sim_links=hub().sim_links(),
    )


@bp.post("/alerts/<int:event_id>/ack")
@permission_required("security:view")
def ack_alert(event_id):
    db = get_db()
    db.execute("UPDATE events SET acknowledged=1 WHERE id=?", (event_id,))
    db.commit()
    return ok()


@bp.post("/alerts/ack-all")
@permission_required("security:view")
def ack_all():
    db = get_db()
    n = db.execute("UPDATE events SET acknowledged=1 WHERE acknowledged=0 AND severity IN ('suspect','denied')").rowcount
    log_event(db, "admin", f"{n} alerte(s) marquée(s) comme traitée(s)", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok(count=n)


@bp.get("/notifications")
@permission_required("dashboard:view")
def notifications():
    """Événements récents pour les toasts temps réel (filtrés selon le rôle)."""
    after = request.args.get("after", 0, type=int)
    db = get_db()
    if g.user["role"] == "admin":
        rows = db.execute("SELECT id, ts, username, device_key, category, action, result, severity FROM events "
                          "WHERE id>? AND (severity!='normal' OR category='command') ORDER BY id DESC LIMIT 15",
                          (after,)).fetchall()
    else:
        rows = db.execute("SELECT id, ts, username, device_key, category, action, result, severity FROM events "
                          "WHERE id>? AND (username=? OR category='sensor') AND (severity!='normal' OR category='command') "
                          "ORDER BY id DESC LIMIT 15", (after, g.user["username"])).fetchall()
    last_id = db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
    return ok(items=[dict(r) for r in rows], last_id=last_id)


# ---------------------------------------------------------------------------
# Simulation (admin, démonstration devant le jury)
# ---------------------------------------------------------------------------
@bp.post("/simulation/link")
@permission_required("users:manage")
def sim_link():
    body = request.get_json(silent=True) or {}
    key, up = body.get("device"), body.get("online")
    if not isinstance(up, bool) or not hub().set_sim_link(str(key), up):
        return fail("Paramètres invalides ou simulation inactive.")
    log_event(get_db(), "system", f"[SIMULATION] Liaison {'rétablie' if up else 'coupée'}", "info", "normal",
              username=g.user["username"], device_key=key, ip=client_ip())
    return ok(links=hub().sim_links())


@bp.post("/simulation/visitor")
@permission_required("devices:view")
def sim_visitor():
    """Simulation uniquement : fait approcher / éloigner le personnage virtuel.
    Le serveur ne crée PAS d'événement de détection : c'est le PIR virtuel qui
    signalera un mouvement s'il entre dans sa zone (même chemin qu'un vrai capteur)."""
    action = (request.get_json(silent=True) or {}).get("action")
    if not hub().simulation:
        return fail("Mode réel : la détection provient uniquement du capteur PIR physique.", 409)
    if not hub().set_visitor(str(action)):
        return fail("Action invalide.")
    log_event(get_db(), "system", "[SIMULATION] Personnage virtuel : " +
              ("s'approche de la porte" if action == "approach" else "s'éloigne de la porte"),
              "info", "normal", username=g.user["username"], ip=client_ip())
    return ok(world=hub().world_state())


@bp.post("/simulation/keypad")
@permission_required("devices:view")
def sim_keypad():
    """Simulation : saisie sur le clavier VIRTUEL de la porte. Le code part signé (HMAC) comme depuis
    le vrai clavier et est vérifié par le serveur. Il n'est jamais journalisé."""
    code = str((request.get_json(silent=True) or {}).get("code", ""))
    if not hub().simulation:
        return fail("Mode réel : utilisez le clavier physique de la porte.", 409)
    if not code.isdigit() or not 1 <= len(code) <= 12:
        return fail("Saisie invalide (chiffres uniquement).")
    if not hub().press_code(code):
        return fail("Clavier hors ligne : saisie impossible.", 409)
    return ok()


@bp.put("/door-code")
@permission_required("devices:control:door")
def set_door_code():
    """Définit le code d'accès de la porte (administrateur). Exige le mot de passe du compte."""
    from .keypad import code_problem, set_door_code as save
    db = get_db()
    body = request.get_json(silent=True) or {}
    row = db.execute("SELECT password_hash FROM administrateurs WHERE admin_id=?", (g.user["id"],)).fetchone()
    if row is None or not check_password_hash(row["password_hash"], str(body.get("password", ""))[:128]):
        log_event(db, "security", "Modification du code de la porte refusée (mot de passe incorrect)", "denied",
                  "suspect", username=g.user["username"], device_key="keypad", ip=client_ip())
        return fail("Mot de passe du compte incorrect.", 403)
    code = str(body.get("code", ""))
    problem = code_problem(code)
    if problem:
        return fail(problem)
    if code != str(body.get("confirm", "")):
        return fail("Les deux saisies du code ne correspondent pas.")
    attempts, delay = body.get("essais_max"), body.get("delai_entree_s")
    if attempts is not None and attempts not in (2, 3, 4, 5):
        return fail("Nombre d'essais : entre 2 et 5.")
    if delay is not None and (not isinstance(delay, int) or not 10 <= delay <= 120):
        return fail("Délai d'entrée : entre 10 et 120 secondes.")
    save(db, code, attempts, delay)
    with hub().lock:
        hub().entry.reset()
        hub().conn.commit()
    log_event(db, "admin", "Code d'accès de la porte modifié (empreinte enregistrée)", "authorized", "normal",
              username=g.user["username"], device_key="keypad", ip=client_ip())
    return ok()


@bp.post("/simulation/forge")
@permission_required("users:manage")
def sim_forge():
    """Démontre le rejet d'un message falsifié (signature HMAC invalide)."""
    if not hub().simulation:
        return fail("Disponible uniquement en mode simulation.")
    hub().inject_forged_message()
    return ok()


# ---------------------------------------------------------------------------
# Journalisation
# ---------------------------------------------------------------------------
def _log_query(args):
    where, params = [], []
    if g.user["role"] != "admin":           # un utilisateur standard ne voit que ses actions
        where.append("username=?")
        params.append(g.user["username"])
    elif args.get("user"):
        where.append("username=?")
        params.append(clean_text(args.get("user"), 32))
    if args.get("device"):
        where.append("device_key=?")
        params.append(clean_text(args.get("device"), 20))
    if args.get("category") in ("auth", "command", "security", "sensor", "system", "admin"):
        where.append("category=?")
        params.append(args["category"])
    if args.get("result") in ("authorized", "denied", "info"):
        where.append("result=?")
        params.append(args["result"])
    if args.get("severity") in ("normal", "suspect", "denied"):
        where.append("severity=?")
        params.append(args["severity"])
    for field, op, suffix in (("from", ">=", "T00:00:00"), ("to", "<=", "T23:59:59")):
        val = args.get(field, "")
        try:
            datetime.strptime(val, "%Y-%m-%d")
            where.append(f"ts {op} ?")
            params.append(val + suffix)
        except ValueError:
            pass
    if args.get("q"):
        where.append("(action LIKE ? OR details LIKE ?)")
        q = f"%{clean_text(args.get('q'), 60)}%"
        params += [q, q]
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return clause, params


@bp.get("/logs")
@permission_required("logs:view")
def logs():
    db = get_db()
    clause, params = _log_query(request.args)
    page = max(1, request.args.get("page", 1, type=int))
    size = min(100, max(10, request.args.get("size", 25, type=int)))
    total = db.execute(f"SELECT COUNT(*) FROM events{clause}", params).fetchone()[0]
    rows = db.execute(f"SELECT id, ts, username, device_key, category, action, result, severity, ip, details "
                      f"FROM events{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                      params + [size, (page - 1) * size]).fetchall()
    users = [r[0] for r in db.execute("SELECT DISTINCT username FROM events WHERE username IS NOT NULL ORDER BY 1")]
    return ok(items=[dict(r) for r in rows], total=total, page=page, size=size,
              users=users if g.user["role"] == "admin" else [g.user["username"]])


@bp.get("/logs/export.csv")
@permission_required("logs:view")
def logs_export():
    clause, params = _log_query(request.args)
    rows = get_db().execute(f"SELECT ts, username, device_key, category, action, result, severity, ip "
                            f"FROM events{clause} ORDER BY id DESC LIMIT 5000", params).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Date (UTC)", "Utilisateur", "Dispositif", "Catégorie", "Action", "Résultat", "Niveau", "IP"])
    for r in rows:
        # Neutralise l'injection de formules dans les tableurs
        w.writerow([("'" + str(v)) if str(v or "").startswith(("=", "+", "-", "@")) else (v or "") for v in r])
    log_event(get_db(), "admin", "Export CSV du journal", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=journal_securehome.csv"})


# ---------------------------------------------------------------------------
# Gestion des utilisateurs standards (administrateur, limité à SES maisons)
# ---------------------------------------------------------------------------
def _visible_user(db, uid):
    """Un administrateur gère les utilisateurs de ses maisons et les inscriptions en attente
    sans maison ; le super-administrateur voit tout."""
    u = db.execute("SELECT * FROM utilisateurs WHERE user_id=?", (uid,)).fetchone()
    if u is None:
        return None
    if has_permission(g.user, "admins:manage") or u["maison_id"] in g.user["maisons"] \
            or (u["maison_id"] is None and u["statut"] == "en_attente"):
        return u
    return None


def _user_row(db, r):
    m = db.execute("SELECT libelle FROM maisons WHERE maison_id=?", (r["maison_id"],)).fetchone() if r["maison_id"] else None
    return {"id": r["user_id"], "nom": r["nom"], "prenom": r["prenom"], "full_name": f"{r['prenom']} {r['nom']}",
            "email": r["email"], "telephone": mask_phone(r["telephone"]) if r["telephone"] else None,
            "statut": r["statut"], "email_verified": bool(r["email_verified"]), "maison_id": r["maison_id"],
            "maison": m["libelle"] if m else None, "last_login": r["last_login"], "date_creation": r["date_creation"],
            "locked": bool(r["locked_until"] and r["locked_until"] > now_iso())}


@bp.get("/users")
@permission_required("users:manage")
def users_list():
    db = get_db()
    marks = ",".join("?" * len(g.user["maisons"])) or "NULL"
    if has_permission(g.user, "admins:manage"):
        rows = db.execute("SELECT * FROM utilisateurs ORDER BY statut='actif', date_creation DESC").fetchall()
    else:
        rows = db.execute(f"SELECT * FROM utilisateurs WHERE maison_id IN ({marks})"
                          f" OR (maison_id IS NULL AND statut='en_attente') ORDER BY statut='actif', date_creation DESC",
                          g.user["maisons"]).fetchall()
    houses = [dict(h) for h in db.execute(f"SELECT maison_id, libelle FROM maisons WHERE maison_id IN ({marks})",
                                          g.user["maisons"])]
    return ok(users=[_user_row(db, r) for r in rows], houses=houses,
              permissions={role: sorted(p) for role, p in PERMISSIONS.items()})


@bp.post("/users")
@permission_required("users:manage")
def users_create():
    """Création directe d'un utilisateur STANDARD par un administrateur, pour une de ses maisons.
    Aucun compte administrateur ne peut être créé ici (processus de vérification dédié)."""
    from .auth import EMAIL_RE, NAME_RE, email_taken
    db = get_db()
    body = request.get_json(silent=True) or {}
    nom, prenom = clean_text(body.get("nom"), 50), clean_text(body.get("prenom"), 50)
    email = clean_text(body.get("email"), 254).lower()
    password, maison_id = str(body.get("password", "")), body.get("maison_id")
    if not NAME_RE.match(nom) or not NAME_RE.match(prenom):
        return fail("Nom et prénom invalides (2 à 50 lettres).")
    if not EMAIL_RE.match(email):
        return fail("Adresse e-mail invalide.")
    if maison_id not in g.user["maisons"]:
        return fail("Vous ne pouvez rattacher un utilisateur qu'à une maison que vous administrez.", 403)
    errs = password_policy_errors(password)
    if errs:
        return fail("Mot de passe trop faible : " + ", ".join(errs) + ".")
    if email_taken(db, email):
        return fail("Cette adresse e-mail est déjà utilisée.", 409)
    db.execute("INSERT INTO utilisateurs (nom, prenom, email, password_hash, email_verified, date_creation, statut,"
               " maison_id, approuve_par) VALUES (?,?,?,?,0,?, 'actif', ?, ?)",
               (nom, prenom, email, generate_password_hash(password), now_iso(), maison_id, g.user["id"]))
    log_event(db, "admin", f"Création de l'utilisateur {email}", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok()


@bp.put("/users/<int:uid>")
@permission_required("users:manage")
def users_update(uid):
    db = get_db()
    u = _visible_user(db, uid)
    if u is None:
        return fail("Utilisateur introuvable.", 404)
    body = request.get_json(silent=True) or {}
    changes = []
    if "maison_id" in body:
        if body["maison_id"] not in g.user["maisons"]:
            return fail("Maison non autorisée.", 403)
        db.execute("UPDATE utilisateurs SET maison_id=? WHERE user_id=?", (body["maison_id"], uid))
        changes.append("maison attribuée")
    if "statut" in body:
        st = body["statut"]
        if st not in ("actif", "suspendu", "refuse"):
            return fail("Statut invalide.")
        if st == "actif":
            maison = body.get("maison_id", u["maison_id"])
            if maison not in g.user["maisons"]:
                return fail("Attribuez d'abord une de vos maisons à cet utilisateur.", 409)
            if u["statut"] == "en_attente" and not u["email_verified"]:
                return fail("L'utilisateur doit d'abord vérifier son adresse e-mail.", 409)
            db.execute("UPDATE utilisateurs SET approuve_par=? WHERE user_id=?", (g.user["id"], uid))
        db.execute("UPDATE utilisateurs SET statut=? WHERE user_id=?", (st, uid))
        changes.append(st)
    if body.get("password"):
        errs = password_policy_errors(str(body["password"]))
        if errs:
            return fail("Mot de passe trop faible : " + ", ".join(errs) + ".")
        db.execute("UPDATE utilisateurs SET password_hash=? WHERE user_id=?",
                   (generate_password_hash(str(body["password"])), uid))
        changes.append("mot de passe réinitialisé")
    if body.get("unlock"):
        db.execute("UPDATE utilisateurs SET locked_until=NULL, failed_attempts=0 WHERE user_id=?", (uid,))
        changes.append("déverrouillé")
    db.commit()
    log_event(db, "admin", f"Utilisateur {u['email']} : {', '.join(changes) or 'aucun changement'}",
              "authorized", "normal", username=g.user["username"], ip=client_ip())
    return ok()


@bp.delete("/users/<int:uid>")
@permission_required("users:manage")
def users_delete(uid):
    db = get_db()
    u = _visible_user(db, uid)
    if u is None:
        return fail("Utilisateur introuvable.", 404)
    db.execute("DELETE FROM utilisateurs WHERE user_id=?", (uid,))
    log_event(db, "admin", f"Suppression de l'utilisateur {u['email']}", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok()
