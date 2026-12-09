"""
Couche de sécurité transverse :

- RBAC : matrice rôle → permissions, appliquée CÔTÉ SERVEUR par décorateurs.
- Sessions : expiration d'inactivité, rotation à la connexion.
- CSRF : jeton par session vérifié sur toute requête modifiante.
- Validation des entrées.
- Signature HMAC-SHA256 + nonce + horodatage des messages dispositifs (anti-rejeu).
- En-têtes HTTP de sécurité (CSP, X-Frame-Options, ...).
"""
import hashlib
import hmac
import json
import re
import secrets
import time
from functools import wraps

from flask import abort, current_app, g, jsonify, redirect, request, session, url_for

from .db import get_db, log_event

# ---------------------------------------------------------------------------
# RBAC — matrice des permissions
# ---------------------------------------------------------------------------
# Le rôle n'est JAMAIS lu depuis le frontend : il découle de la table où se trouve
# le compte (administrateurs / utilisateurs) et, pour un administrateur, de son niveau.
PERMISSIONS = {
    "user": {
        "dashboard:view",
        "devices:view",
        "devices:control:led",   # l'utilisateur standard ne pilote que l'éclairage
        "devices:control:led2",
        "logs:view",             # uniquement ses propres actions
        "account:self",          # consulter ses propres informations
        "system:refresh",
    },
}
PERMISSIONS["admin"] = PERMISSIONS["user"] | {
    "devices:control:door",
    "devices:control:buzzer",
    "security:view",             # alertes et centre de sécurité
    "logs:view_all",
    "users:manage",              # utilisateurs standards de SES maisons
    "notifications:view",        # historique des alertes e-mail
    "alerts:receive",
    "houses:request",            # demander l'administration d'une autre maison
}
# Super-administrateur = vérificateur habilité (création initiale contrôlée)
PERMISSIONS["super_admin"] = PERMISSIONS["admin"] | {
    "admins:manage",             # suspendre / réactiver des administrateurs
    "requests:review",           # examiner les demandes (propriété, justificatifs)
    "houses:manage",             # registre des maisons / titres fonciers
    "alerts:configure",          # règles d'alerte et anti-spam
}

ROLE_LABELS = {"admin": "Administrateur", "super_admin": "Super-administrateur", "user": "Utilisateur standard"}


def perm_role(user) -> str:
    """Clé RBAC d'un compte : 'super_admin', 'admin' ou 'user'."""
    if user is None:
        return ""
    if user["role"] == "admin" and user.get("niveau") == "super_admin":
        return "super_admin"
    return user["role"]


def has_permission(user_or_role, perm: str) -> bool:
    role = user_or_role if isinstance(user_or_role, str) else perm_role(user_or_role)
    return perm in PERMISSIONS.get(role, set())


def client_ip() -> str:
    return request.remote_addr or "?"


# ---------------------------------------------------------------------------
# Compte courant & décorateurs
# ---------------------------------------------------------------------------
def load_account(db, account_type: str, account_id: int):
    """Charge un compte ACTIF et ses maisons autorisées. Retourne un dict ou None."""
    if account_type == "admin":
        r = db.execute("SELECT * FROM administrateurs WHERE admin_id=?", (account_id,)).fetchone()
        if r is None or r["statut"] != "actif":
            return None
        maisons = [m[0] for m in db.execute(
            "SELECT am.maison_id FROM autorisations_maison am JOIN maisons m ON m.maison_id=am.maison_id"
            " WHERE am.admin_id=? AND am.statut='active' AND m.statut_verification='verifiee'", (account_id,))]
        return {"id": r["admin_id"], "role": "admin", "niveau": r["niveau"], "email": r["email"],
                "username": r["email"], "nom": r["nom"], "prenom": r["prenom"],
                "full_name": f"{r['prenom']} {r['nom']}", "telephone": r["telephone"], "maisons": maisons}
    r = db.execute("SELECT * FROM utilisateurs WHERE user_id=?", (account_id,)).fetchone()
    if r is None or r["statut"] != "actif":
        return None
    maison_ok = r["maison_id"] and db.execute(
        "SELECT 1 FROM maisons WHERE maison_id=? AND statut_verification='verifiee'", (r["maison_id"],)).fetchone()
    return {"id": r["user_id"], "role": "user", "niveau": None, "email": r["email"], "username": r["email"],
            "nom": r["nom"], "prenom": r["prenom"], "full_name": f"{r['prenom']} {r['nom']}",
            "telephone": r["telephone"], "maisons": [r["maison_id"]] if maison_ok else []}


def load_current_user():
    """Charge le compte de la session et applique l'expiration d'inactivité."""
    g.user = None
    uid, acct = session.get("uid"), session.get("acct")
    if uid is None or acct not in ("admin", "user"):
        if uid is not None:
            session.clear()            # ancienne session (v1) : reconnexion obligatoire
        return
    last = session.get("last_activity", 0)
    if time.time() - last > current_app.config["SESSION_IDLE_TIMEOUT"]:
        session.clear()
        g.session_expired = True
        return
    user = load_account(get_db(), acct, uid)
    # Compte supprimé, suspendu ou niveau modifié → session invalidée immédiatement.
    if user is None or perm_role(user) != session.get("perm_role"):
        session.clear()
        return
    session["last_activity"] = time.time()
    g.user = user


def can_access_house(user, maison_id) -> bool:
    return bool(user) and maison_id in user["maisons"]


def _wants_json() -> bool:
    return request.path.startswith("/api/")


def _deny(status: int, message: str, perm: str | None = None):
    """Journalise un accès refusé puis renvoie 401/403.
    Une COMMANDE envoyée sans authentification déclenche une alerte (e-mail aux administrateurs)."""
    if status == 401 and request.method == "POST" and request.path.startswith("/api/devices/") \
            and request.path.endswith("/command"):
        device = request.path.split("/")[3]
        current_app.extensions["notifier"].raise_alert(
            get_db(), "commande_non_authentifiee",
            f"Commande sans session reçue pour « {device[:20]} » depuis {client_ip()} : refusée (HTTP 401).",
            device_key=device if device in _known_devices() else None, ip=client_ip())
    else:
        log_event(
            get_db(), "security", f"Accès refusé : {request.method} {request.path}",
            result="denied", severity="denied",
            username=g.user["username"] if g.get("user") else None,
            ip=client_ip(), details={"permission": perm, "status": status},
        )
    if _wants_json():
        resp = jsonify({"ok": False, "error": message})
        resp.status_code = status
        return resp
    if status == 401:
        return redirect(url_for("auth.login", next=request.path))
    abort(status)


def _known_devices():
    return {r[0] for r in get_db().execute("SELECT key FROM devices")}


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            if _wants_json():
                return _deny(401, "Authentification requise.")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def permission_required(perm: str):
    """Exige une permission précise (vérifiée à chaque requête, côté serveur)."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not has_permission(g.user, perm):
                return _deny(403, "Permission insuffisante pour cette action.", perm)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------
def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def verify_csrf():
    """Vérifie le jeton sur toute requête modifiante (formulaire ou en-tête AJAX)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    # L'endpoint d'ingestion des dispositifs est authentifié par HMAC, pas par session.
    if request.endpoint == "api.device_ingest":
        return
    # Requête API sans session : on laisse login_required répondre 401 (et journaliser).
    if g.get("user") is None and request.path.startswith("/api/"):
        return
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    expected = session.get("csrf", "")
    if not expected or not hmac.compare_digest(sent, expected):
        current_app.extensions["notifier"].raise_alert(
            get_db(), "securite", f"Requête {request.method} {request.path} avec un jeton CSRF invalide (falsification possible).",
            username=g.user["username"] if g.get("user") else None, ip=client_ip(), gravite="moyen")
        if _wants_json():
            resp = jsonify({"ok": False, "error": "Jeton CSRF invalide ou expiré. Rechargez la page."})
            resp.status_code = 400
            return resp
        abort(400)


# ---------------------------------------------------------------------------
# Validation des entrées
# ---------------------------------------------------------------------------
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


def validate_username(value: str) -> bool:
    return bool(value) and bool(USERNAME_RE.match(value))


def password_policy_errors(pw: str) -> list[str]:
    errors = []
    if len(pw) < 10:
        errors.append("au moins 10 caractères")
    if not re.search(r"[A-Z]", pw):
        errors.append("une majuscule")
    if not re.search(r"[a-z]", pw):
        errors.append("une minuscule")
    if not re.search(r"\d", pw):
        errors.append("un chiffre")
    if not re.search(r"[^A-Za-z0-9]", pw):
        errors.append("un caractère spécial")
    return errors


def clean_text(value, max_len=80) -> str:
    value = (value or "").strip()
    return re.sub(r"[\x00-\x1f<>]", "", value)[:max_len]


# ---------------------------------------------------------------------------
# HMAC pour les messages dispositifs (plateforme ⇄ ESP32 / Node-RED)
# ---------------------------------------------------------------------------
def _canonical(payload: dict) -> bytes:
    body = {k: v for k, v in payload.items() if k != "sig"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign_payload(payload: dict, key: str) -> dict:
    """Ajoute ts + nonce + signature HMAC-SHA256 à un message."""
    payload = dict(payload)
    payload.setdefault("ts", int(time.time()))
    payload.setdefault("nonce", secrets.token_hex(8))
    payload["sig"] = hmac.new(key.encode(), _canonical(payload), hashlib.sha256).hexdigest()
    return payload


_seen_nonces: dict[str, float] = {}


def verify_payload(payload: dict, key: str, max_skew: int) -> tuple[bool, str]:
    """Vérifie signature, fraîcheur et unicité du nonce (anti-rejeu)."""
    sig = payload.get("sig")
    if not isinstance(sig, str):
        return False, "signature absente"
    expected = hmac.new(key.encode(), _canonical(payload), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False, "signature invalide"
    try:
        ts = int(payload.get("ts", 0))
    except (TypeError, ValueError):
        return False, "horodatage invalide"
    now = time.time()
    if abs(now - ts) > max_skew:
        return False, "message périmé (rejeu possible)"
    nonce = str(payload.get("nonce", ""))
    for n, t in list(_seen_nonces.items()):
        if now - t > max_skew * 2:
            _seen_nonces.pop(n, None)
    if not nonce or nonce in _seen_nonces:
        return False, "nonce déjà utilisé (rejeu)"
    _seen_nonces[nonce] = now
    return True, "ok"


# ---------------------------------------------------------------------------
# En-têtes HTTP de sécurité
# ---------------------------------------------------------------------------
CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


def apply_security_headers(resp):
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    if current_app.config.get("SESSION_COOKIE_SECURE"):
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return resp
