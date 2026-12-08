"""
Authentification et inscription.

Connexion : un seul formulaire (e-mail + mot de passe). Le RÔLE est déterminé par le
serveur selon la table où se trouve le compte — jamais par un champ du formulaire.
    administrateur → /admin        utilisateur → /espace

Inscription utilisateur (/register) :
    formulaire → compte « en_attente » → lien de vérification e-mail →
    un administrateur valide le compte et lui attribue une maison → « actif »

Inscription administrateur (/register/admin) :
    formulaire + titre foncier + justificatif → compte « en_attente » + demande
    → contrôles automatiques (titre présent au registre ? maison déjà rattachée ?)
    → vérification e-mail → vérification du téléphone (code à 6 chiffres)
    → examen du justificatif par un super-administrateur habilité → approbation
    → compte « actif » + autorisation sur la maison
"""
import hmac
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from flask import (Blueprint, abort, current_app, g, redirect, render_template, request, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import crypto
from .db import get_db, log_event, now_iso
from .mailer import send_email
from .security import client_ip, csrf_token, password_policy_errors, perm_role, load_account

bp = Blueprint("auth", __name__)

# Hash factice : on vérifie toujours un hash, même si le compte n'existe pas,
# pour que le temps de réponse ne révèle pas les adresses enregistrées.
_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")
GENERIC_ERROR = "Adresse e-mail ou mot de passe incorrect."
GENERIC_SIGNUP = ("Si ces informations sont valides, un e-mail de vérification vient d'être envoyé. "
                  "Suivez le lien qu'il contient pour continuer.")

NAME_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ' \-]{2,50}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}$")
PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")
ALLOWED_DOCS = {"pdf": b"%PDF", "png": b"\x89PNG", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff"}


def notifier():
    return current_app.extensions["notifier"]


# ===================================================================== Utilitaires
def _record_attempt(db, email, success, reason):
    db.execute("INSERT INTO login_attempts (ts, username, ip, success, reason) VALUES (?,?,?,?,?)",
               (now_iso(), email, client_ip(), 1 if success else 0, reason))
    db.commit()


def _safe_next(target):
    """Empêche les redirections ouvertes : uniquement des chemins internes."""
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return None


def _clean(value, n=60):
    return (value or "").strip()[:n]


def _normalize_phone(value):
    return re.sub(r"[\s.\-()]", "", value or "")


def email_taken(db, email) -> bool:
    return bool(db.execute("SELECT 1 FROM administrateurs WHERE email=? UNION SELECT 1 FROM utilisateurs WHERE email=?",
                           (email, email)).fetchone())


def _too_many_signups(db) -> bool:
    hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    n = db.execute("SELECT COUNT(*) FROM events WHERE category='auth' AND action LIKE 'Inscription%' AND ip=? AND ts>=?",
                   (client_ip(), hour_ago)).fetchone()[0]
    return n >= 5


def _identity_errors(form, phone_required):
    errors = []
    nom, prenom = _clean(form.get("nom"), 50), _clean(form.get("prenom"), 50)
    email = _clean(form.get("email"), 254).lower()
    phone = _normalize_phone(form.get("telephone"))
    pw, pw2 = form.get("password", "")[:128], form.get("password2", "")[:128]
    if not NAME_RE.match(nom):
        errors.append("Nom invalide (2 à 50 lettres).")
    if not NAME_RE.match(prenom):
        errors.append("Prénom invalide (2 à 50 lettres).")
    if not EMAIL_RE.match(email):
        errors.append("Adresse e-mail invalide.")
    if (phone_required or phone) and not PHONE_RE.match(phone):
        errors.append("Numéro de téléphone invalide : format international, ex. +212612345678.")
    pol = password_policy_errors(pw)
    if pol:
        errors.append("Mot de passe trop faible : " + ", ".join(pol) + ".")
    if pw != pw2:
        errors.append("Les deux mots de passe ne correspondent pas.")
    return errors, {"nom": nom, "prenom": prenom, "email": email, "telephone": phone or None, "password": pw}


def create_verification(db, account_type, account_id, canal, minutes):
    """Crée un jeton (e-mail) ou un code (téléphone). Seule son empreinte est stockée."""
    secret = crypto.new_token() if canal == "email" else crypto.new_otp()
    db.execute("UPDATE verifications SET used=1 WHERE account_type=? AND account_id=? AND canal=? AND used=0",
               (account_type, account_id, canal))
    db.execute("INSERT INTO verifications (account_type, account_id, canal, secret_hash, expires_at, created_at)"
               " VALUES (?,?,?,?,?,?)",
               (account_type, account_id, canal, crypto.sha256(secret),
                (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(), now_iso()))
    db.commit()
    return secret


def current_lan_ip() -> str | None:
    """Adresse IPv4 du PC sur le réseau actuel (Wi-Fi / partage de connexion).
    Aucune donnée n'est envoyée : on demande seulement au système quelle interface il utiliserait."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))          # adresse de documentation, jamais contactée
            ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


def send_email_verification(db, account_type, account_id, email, prenom):
    token = create_verification(db, account_type, account_id, "email", 24 * 60)
    path = url_for("auth.verify_email", token=token)
    # Lien principal : l'ordinateur qui héberge SecureHome (fonctionne toujours, même pare-feu fermé).
    port = request.host.rsplit(":", 1)[1] if ":" in request.host else "80"
    local = current_app.config["APP_BASE_URL"] or f"{request.scheme}://127.0.0.1:{port}"
    lines = [f"Sur l'ordinateur où fonctionne SecureHome :\n{local}{path}"]
    # Lien secondaire : téléphone sur le même Wi-Fi (nécessite d'autoriser l'application dans le pare-feu).
    lan = current_app.config["APP_LAN_URL"]
    if lan == "auto":                      # adresse ACTUELLE du PC sur le réseau (change selon le Wi-Fi)
        ip = current_lan_ip()
        lan = f"{request.scheme}://{ip}:{port}" if ip else ""
    if lan:
        lines.append(f"Depuis un téléphone connecté au même Wi-Fi :\n{lan}{path}")
    send_email(db, email, "SecureHome — vérifiez votre adresse e-mail",
               f"Bonjour {prenom},\n\nPour vérifier votre adresse e-mail, ouvrez l'un de ces liens (valables 24 h, "
               f"utilisables une seule fois) :\n\n" + "\n\n".join(lines) + "\n\n"
               "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.")


def send_phone_code(db, admin_id, phone):
    code = create_verification(db, "admin", admin_id, "telephone", 10)
    return notifier().send_otp(db, phone, code)


def _save_document(file) -> tuple[str, str, str] | None:
    """Valide et stocke CHIFFRÉ un justificatif (PDF/PNG/JPG, ≤ 5 Mo). Retourne (fichier, nom, type)."""
    if not file or not file.filename:
        return None
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    data = file.read(5 * 1024 * 1024 + 1)
    if ext not in ALLOWED_DOCS or len(data) > 5 * 1024 * 1024 or not data.startswith(ALLOWED_DOCS[ext]):
        raise ValueError("Justificatif refusé : PDF, PNG ou JPG authentique de 5 Mo maximum.")
    os.makedirs(current_app.config["UPLOAD_DIR"], exist_ok=True)
    name = crypto.new_token()[:32] + ".bin"
    with open(os.path.join(current_app.config["UPLOAD_DIR"], name), "wb") as fh:
        fh.write(crypto.encrypt_bytes(data))
    safe_original = re.sub(r"[^A-Za-z0-9._\-]", "_", file.filename)[-80:]
    return name, safe_original, "application/pdf" if ext == "pdf" else f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}"


def create_house_request(db, admin_id, titre_raw, type_demande, file):
    """Crée une demande d'administration de maison avec contrôles automatiques côté serveur.
    La simple saisie d'un titre foncier n'est JAMAIS une preuve : la demande reste
    au mieux « à examiner » par un vérificateur habilité."""
    titre = crypto.normalize_titre(titre_raw)
    if not crypto.valid_titre(titre):
        raise ValueError("Numéro de titre foncier invalide (lettres, chiffres, / et -).")
    if type_demande not in ("proprietaire", "gestionnaire"):
        raise ValueError("Type de demande invalide.")
    doc = _save_document(file)
    if doc is None:
        raise ValueError("Un justificatif (titre foncier, acte ou mandat de gestion) est obligatoire.")
    idx = crypto.titre_index(titre)
    maison = db.execute("SELECT * FROM maisons WHERE titre_index=?", (idx,)).fetchone()
    owner_admin = None
    if maison and maison["proprietaire_id"]:
        owner_admin = db.execute("SELECT admin_id FROM proprietaires WHERE proprietaire_id=?",
                                 (maison["proprietaire_id"],)).fetchone()["admin_id"]
    controles = {
        "titre_au_format": True,
        "maison_au_registre": bool(maison),
        "maison_statut": maison["statut_verification"] if maison else None,
        "proprietaire_deja_verifie": bool(owner_admin and owner_admin != admin_id),
        "justificatif_fourni": True,
    }
    statut, motif = "en_attente", None
    if not maison:
        statut, motif = "rejetee", "Titre foncier absent du registre des maisons (information non vérifiable)."
    elif maison["statut_verification"] == "suspendue":
        statut, motif = "suspendue", "Maison suspendue dans le registre."
    elif type_demande == "proprietaire" and controles["proprietaire_deja_verifie"]:
        statut, motif = "suspendue", ("Incohérence : la maison est déjà rattachée à un autre propriétaire vérifié. "
                                      "Vérification documentaire approfondie requise.")
    elif db.execute("SELECT 1 FROM autorisations_maison WHERE admin_id=? AND maison_id=? AND statut='active'",
                    (admin_id, maison["maison_id"])).fetchone():
        raise ValueError("Vous administrez déjà cette maison.")
    cur = db.execute(
        "INSERT INTO demandes_admin (admin_id, maison_id, titre_index, titre_chiffre, type_demande, document_fichier,"
        " document_nom, document_type, statut, controles, motif, date_creation) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (admin_id, maison["maison_id"] if maison else None, idx, crypto.encrypt(titre), type_demande, doc[0], doc[1],
         doc[2], statut, json.dumps(controles), motif, now_iso()))
    db.commit()
    return cur.lastrowid, statut


def refresh_request_status(db, admin_id):
    """Quand e-mail ET téléphone sont vérifiés, les demandes passent « à examiner »."""
    a = db.execute("SELECT email_verified, telephone_verified FROM administrateurs WHERE admin_id=?", (admin_id,)).fetchone()
    if a and a["email_verified"] and a["telephone_verified"]:
        db.execute("UPDATE demandes_admin SET statut='a_examiner' WHERE admin_id=? AND statut='en_attente'", (admin_id,))
        db.commit()


# ===================================================================== Connexion
@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("user"):
        return redirect(home_for(g.user))

    error = None
    info = "Votre session a expiré. Veuillez vous reconnecter." if request.args.get("expired") else None
    email = ""

    if request.method == "POST":
        db = get_db()
        email = _clean(request.form.get("email"), 254).lower()
        password = request.form.get("password", "")[:128]

        if not email or not password:
            error = "Veuillez renseigner l'adresse e-mail et le mot de passe."
        else:
            # Le rôle découle de la table : administrateurs d'abord, puis utilisateurs
            acct, table, idcol = "admin", "administrateurs", "admin_id"
            row = db.execute("SELECT * FROM administrateurs WHERE email=?", (email,)).fetchone()
            if row is None:
                acct, table, idcol = "user", "utilisateurs", "user_id"
                row = db.execute("SELECT * FROM utilisateurs WHERE email=?", (email,)).fetchone()
            now = datetime.now(timezone.utc)

            if row and row["locked_until"] and datetime.fromisoformat(row["locked_until"]) > now:
                remaining = int((datetime.fromisoformat(row["locked_until"]) - now).total_seconds() // 60) + 1
                error = f"Compte temporairement verrouillé après plusieurs échecs. Réessayez dans {remaining} min."
                _record_attempt(db, email, False, "compte verrouillé")
                notifier().raise_alert(db, "connexion_non_autorisee",
                                       f"Tentative de connexion sur le compte verrouillé {email}.",
                                       username=email, ip=client_ip())
            else:
                valid = check_password_hash(row["password_hash"] if row else _DUMMY_HASH, password)
                if row and valid and row["statut"] == "actif":
                    user = load_account(db, acct, row[idcol])
                    session.clear()                      # anti fixation de session
                    session.permanent = True
                    session.update(uid=row[idcol], acct=acct, perm_role=perm_role(user),
                                   login_at=time.time(), last_activity=time.time())
                    csrf_token()
                    db.execute(f"UPDATE {table} SET failed_attempts=0, locked_until=NULL, last_login=? WHERE {idcol}=?",
                               (now_iso(), row[idcol]))
                    _record_attempt(db, email, True, "ok")
                    log_event(db, "auth", f"Connexion réussie ({'administrateur' if acct == 'admin' else 'utilisateur'})",
                              "authorized", "normal", username=email, ip=client_ip())
                    return redirect(_safe_next(request.args.get("next")) or home_for(user))

                if row and valid:
                    # Bon mot de passe mais compte non actif
                    if row["statut"] == "en_attente":
                        error = ("Votre compte est en attente de vérification. Il sera activé après validation "
                                 "(e-mail" + (", téléphone et propriété" if acct == "admin" else " et approbation") + ").")
                        _record_attempt(db, email, False, "compte en attente")
                        log_event(db, "auth", "Connexion refusée : compte en attente", "denied", "normal",
                                  username=email, ip=client_ip())
                    else:
                        error = "Ce compte est inactif. Contactez un administrateur."
                        _record_attempt(db, email, False, f"compte {row['statut']}")
                        notifier().raise_alert(db, "connexion_non_autorisee",
                                               f"Connexion au compte {row['statut']} {email} refusée.",
                                               username=email, ip=client_ip())
                else:
                    error = GENERIC_ERROR
                    reason = "identifiants invalides" if row else "compte inconnu"
                    if row:
                        fails = row["failed_attempts"] + 1
                        locked = None
                        if fails >= current_app.config["MAX_FAILED_LOGINS"]:
                            locked = (now + timedelta(minutes=current_app.config["LOCKOUT_MINUTES"])).isoformat()
                            notifier().raise_alert(db, "echecs_multiples",
                                                   f"{fails} échecs consécutifs sur {email} : compte verrouillé "
                                                   f"{current_app.config['LOCKOUT_MINUTES']} min (force brute suspectée).",
                                                   username=email, ip=client_ip())
                            fails = 0
                        db.execute(f"UPDATE {table} SET failed_attempts=?, locked_until=? WHERE {idcol}=?",
                                   (fails, locked, row[idcol]))
                        db.commit()
                    _record_attempt(db, email, False, reason)
                    log_event(db, "auth", f"Échec de connexion ({reason})", "denied", "denied",
                              username=email, ip=client_ip())
                    # Balayage d'adresses depuis une même IP
                    window = (now - timedelta(minutes=15)).isoformat()
                    n_ip = db.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=? AND success=0 AND ts>=?",
                                      (client_ip(), window)).fetchone()[0]
                    if n_ip >= 10 and n_ip % 10 == 0:
                        notifier().raise_alert(db, "echecs_multiples",
                                               f"{n_ip} échecs de connexion en 15 min depuis l'adresse {client_ip()}.",
                                               ip=client_ip())

    # Comptes de démonstration affichés seulement s'ils existent encore
    db = get_db()
    demo = {k: bool(db.execute(f"SELECT 1 FROM {t} WHERE email=?", (current_app.config[c],)).fetchone())
            for k, t, c in (("admin", "administrateurs", "SEED_ADMIN_EMAIL"), ("user", "utilisateurs", "SEED_USER_EMAIL"))}
    return render_template("login.html", error=error, info=info, email=email, demo=demo,
                           demo_admin=current_app.config["SEED_ADMIN_EMAIL"], demo_user=current_app.config["SEED_USER_EMAIL"])


def home_for(user):
    return url_for("admin.home") if user["role"] == "admin" else url_for("views.espace")


@bp.route("/logout", methods=["POST"])
def logout():
    if g.get("user"):
        log_event(get_db(), "auth", "Déconnexion", "info", "normal", username=g.user["username"], ip=client_ip())
    session.clear()
    return redirect(url_for("auth.login"))


# ===================================================================== Inscriptions
@bp.route("/register", methods=["GET", "POST"])
def register_user():
    if g.get("user"):
        return redirect(home_for(g.user))
    errors, values, done = [], {}, False
    if request.method == "POST":
        db = get_db()
        errors, values = _identity_errors(request.form, phone_required=False)
        if not request.form.get("consent"):
            errors.append("Vous devez accepter les conditions d'utilisation.")
        if not errors and _too_many_signups(db):
            errors.append("Trop d'inscriptions depuis votre adresse. Réessayez plus tard.")
        if not errors:
            if email_taken(db, values["email"]):
                # Pas de divulgation : on prévient le titulaire de l'adresse, réponse identique.
                send_email(db, values["email"], "SecureHome — tentative d'inscription",
                           "Une inscription a été tentée avec votre adresse, qui possède déjà un compte. "
                           "Si ce n'était pas vous, ignorez ce message.")
            else:
                cur = db.execute(
                    "INSERT INTO utilisateurs (nom, prenom, email, telephone, password_hash, date_creation, statut)"
                    " VALUES (?,?,?,?,?,?, 'en_attente')",
                    (values["nom"], values["prenom"], values["email"], values["telephone"],
                     generate_password_hash(values["password"]), now_iso()))
                db.commit()
                send_email_verification(db, "user", cur.lastrowid, values["email"], values["prenom"])
            log_event(db, "auth", "Inscription utilisateur demandée", "info", "normal",
                      username=values["email"], ip=client_ip())
            done = True
    values.pop("password", None)
    return render_template("register_user.html", errors=errors, v=values, done=done, message=GENERIC_SIGNUP)


@bp.route("/register/admin", methods=["GET", "POST"])
def register_admin():
    """Demande de compte administrateur. Le niveau est TOUJOURS 'admin' et le statut
    'en_attente' : aucun champ du formulaire ne peut attribuer un rôle."""
    if g.get("user"):
        return redirect(home_for(g.user))
    errors, values, done = [], {}, False
    if request.method == "POST":
        db = get_db()
        errors, values = _identity_errors(request.form, phone_required=True)
        titre = request.form.get("titre_foncier", "")
        type_demande = request.form.get("type_demande", "")
        if not crypto.valid_titre(crypto.normalize_titre(titre)):
            errors.append("Numéro de titre foncier invalide (lettres, chiffres, / et -).")
        if type_demande not in ("proprietaire", "gestionnaire"):
            errors.append("Précisez si vous êtes propriétaire ou gestionnaire autorisé.")
        if not request.form.get("declaration"):
            errors.append("Vous devez certifier l'exactitude des informations fournies.")
        if not errors and _too_many_signups(db):
            errors.append("Trop d'inscriptions depuis votre adresse. Réessayez plus tard.")
        if not errors:
            phone_taken = db.execute("SELECT 1 FROM administrateurs WHERE telephone=?", (values["telephone"],)).fetchone()
            if email_taken(db, values["email"]) or phone_taken:
                if email_taken(db, values["email"]):
                    send_email(db, values["email"], "SecureHome — tentative d'inscription administrateur",
                               "Une demande de compte administrateur a été faite avec votre adresse, qui possède déjà "
                               "un compte. Si ce n'était pas vous, contactez un administrateur.")
                log_event(db, "auth", "Inscription administrateur refusée (doublon e-mail/téléphone)", "denied",
                          "suspect", username=values["email"], ip=client_ip())
                done = True
            else:
                try:
                    cur = db.execute(
                        "INSERT INTO administrateurs (nom, prenom, email, telephone, password_hash, date_creation,"
                        " statut, niveau) VALUES (?,?,?,?,?,?, 'en_attente', 'admin')",
                        (values["nom"], values["prenom"], values["email"], values["telephone"],
                         generate_password_hash(values["password"]), now_iso()))
                    admin_id = cur.lastrowid
                    _rid, statut = create_house_request(db, admin_id, titre, type_demande, request.files.get("justificatif"))
                except ValueError as e:
                    db.rollback()
                    errors.append(str(e))
                else:
                    db.commit()
                    send_email_verification(db, "admin", admin_id, values["email"], values["prenom"])
                    log_event(db, "auth", f"Inscription administrateur demandée (demande {statut})", "info",
                              "normal" if statut == "en_attente" else "suspect", username=values["email"], ip=client_ip())
                    done = True
    values.pop("password", None)
    return render_template("register_admin.html", errors=errors, v=values, done=done, message=GENERIC_SIGNUP)


# ===================================================================== Vérifications
def _consume_token(db, token):
    row = db.execute("SELECT * FROM verifications WHERE canal='email' AND secret_hash=? AND used=0",
                     (crypto.sha256(token),)).fetchone()
    if row is None or datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
        return None
    db.execute("UPDATE verifications SET used=1 WHERE id=?", (row["id"],))
    return row


@bp.get("/verify/email/<token>")
def verify_email(token):
    db = get_db()
    row = _consume_token(db, token[:100])
    if row is None:
        log_event(db, "auth", "Lien de vérification e-mail invalide ou expiré", "denied", "suspect", ip=client_ip())
        return render_template("verify_result.html", ok=False,
                               title="Lien invalide ou expiré",
                               message="Ce lien de vérification n'est plus valable. Recommencez l'inscription "
                                       "ou contactez un administrateur."), 400
    if row["account_type"] == "user":
        db.execute("UPDATE utilisateurs SET email_verified=1 WHERE user_id=?", (row["account_id"],))
        db.commit()
        log_event(db, "auth", "Adresse e-mail vérifiée (utilisateur)", "authorized", "normal", ip=client_ip())
        return render_template("verify_result.html", ok=True, title="Adresse e-mail vérifiée",
                               message="Merci ! Un administrateur doit maintenant valider votre compte et vous "
                                       "attribuer l'accès à une maison. Vous pourrez ensuite vous connecter.")
    a = db.execute("SELECT * FROM administrateurs WHERE admin_id=?", (row["account_id"],)).fetchone()
    db.execute("UPDATE administrateurs SET email_verified=1 WHERE admin_id=?", (a["admin_id"],))
    db.commit()
    log_event(db, "auth", "Adresse e-mail vérifiée (administrateur)", "authorized", "normal",
              username=a["email"], ip=client_ip())
    # Étape suivante : vérification du téléphone (session temporaire, NON authentifiée)
    session["pending_admin"] = {"id": a["admin_id"], "exp": time.time() + 30 * 60}
    if not a["telephone_verified"]:
        send_phone_code(db, a["admin_id"], a["telephone"])
    return redirect(url_for("auth.verify_phone"))


def _pending_admin(db):
    p = session.get("pending_admin")
    if not p or p.get("exp", 0) < time.time():
        session.pop("pending_admin", None)
        return None
    return db.execute("SELECT * FROM administrateurs WHERE admin_id=?", (p["id"],)).fetchone()


@bp.route("/verify/phone", methods=["GET", "POST"])
def verify_phone():
    db = get_db()
    a = _pending_admin(db)
    if a is None:
        return render_template("verify_result.html", ok=False, title="Session de vérification expirée",
                               message="Ouvrez à nouveau le lien reçu par e-mail pour vérifier votre téléphone."), 400
    error = None
    if a["telephone_verified"]:
        refresh_request_status(db, a["admin_id"])
        return render_template("verify_result.html", ok=True, title="Vérifications terminées",
                               message="Votre e-mail et votre téléphone sont vérifiés. Votre demande est transmise à "
                                       "un vérificateur habilité, qui examinera votre justificatif de propriété. "
                                       "Vous serez informé(e) de sa décision par e-mail.")
    if request.method == "POST":
        code = re.sub(r"\D", "", request.form.get("code", ""))[:6]
        v = db.execute("SELECT * FROM verifications WHERE account_type='admin' AND account_id=? AND canal='telephone'"
                       " AND used=0 ORDER BY id DESC LIMIT 1", (a["admin_id"],)).fetchone()
        if v is None or datetime.fromisoformat(v["expires_at"]) < datetime.now(timezone.utc):
            error = "Code expiré. Demandez un nouveau code."
        elif v["attempts"] >= 5:
            error = "Trop d'essais. Demandez un nouveau code."
        elif not hmac.compare_digest(crypto.sha256(code), v["secret_hash"]):
            db.execute("UPDATE verifications SET attempts=attempts+1 WHERE id=?", (v["id"],))
            db.commit()
            error = "Code incorrect."
            log_event(db, "auth", "Code de vérification téléphone incorrect", "denied", "suspect",
                      username=a["email"], ip=client_ip())
        else:
            db.execute("UPDATE verifications SET used=1 WHERE id=?", (v["id"],))
            db.execute("UPDATE administrateurs SET telephone_verified=1 WHERE admin_id=?", (a["admin_id"],))
            db.commit()
            refresh_request_status(db, a["admin_id"])
            log_event(db, "auth", "Téléphone vérifié (administrateur)", "authorized", "normal",
                      username=a["email"], ip=client_ip())
            return redirect(url_for("auth.verify_phone"))
    return render_template("verify_phone.html", error=error, phone=crypto.mask_phone(a["telephone"]),
                           dev=current_app.config["DEV_OUTBOX"])


@bp.post("/verify/phone/resend")
def resend_phone_code():
    db = get_db()
    a = _pending_admin(db)
    if a is None:
        abort(400)
    last = db.execute("SELECT created_at FROM verifications WHERE account_type='admin' AND account_id=?"
                      " AND canal='telephone' ORDER BY id DESC LIMIT 1", (a["admin_id"],)).fetchone()
    if not last or (datetime.now(timezone.utc) - datetime.fromisoformat(last["created_at"])).total_seconds() > 60:
        send_phone_code(db, a["admin_id"], a["telephone"])
    return redirect(url_for("auth.verify_phone"))
