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
PERMISSIONS = {
    "admin": {
        "dashboard:view",
        "devices:view",
        "devices:control:led",
        "devices:control:led2",
        "devices:control:door",
        "devices:control:buzzer",
        "security:view",
        "logs:view",
        "logs:view_all",
        "users:manage",
        "system:refresh",
    },
    "user": {
        "dashboard:view",
        "devices:view",
        "devices:control:led",   # l'utilisateur standard ne pilote que l'éclairage
        "devices:control:led2",
        "logs:view",             # uniquement ses propres actions
        "system:refresh",
    },
}

ROLE_LABELS = {"admin": "Administrateur", "user": "Utilisateur standard"}


def has_permission(role: str, perm: str) -> bool:
    return perm in PERMISSIONS.get(role, set())


def client_ip() -> str:
    return request.remote_addr or "?"


# ---------------------------------------------------------------------------
# Utilisateur courant & décorateurs
# ---------------------------------------------------------------------------
def load_current_user():
    """Charge l'utilisateur de la session et applique l'expiration d'inactivité."""
    g.user = None
    uid = session.get("uid")
    if uid is None:
        return
    last = session.get("last_activity", 0)
    if time.time() - last > current_app.config["SESSION_IDLE_TIMEOUT"]:
        session.clear()
        g.session_expired = True
        return
    user = get_db().execute(
        "SELECT id, username, full_name, role, active FROM users WHERE id=?", (uid,)
    ).fetchone()
    # Compte supprimé/désactivé ou rôle modifié → session invalidée immédiatement.
    if user is None or not user["active"] or user["role"] != session.get("role"):
        session.clear()
        return
    session["last_activity"] = time.time()
    g.user = user


def _wants_json() -> bool:
    return request.path.startswith("/api/")


def _deny(status: int, message: str, perm: str | None = None):
    """Journalise un accès refusé puis renvoie 401/403."""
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
            if not has_permission(g.user["role"], perm):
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
        log_event(get_db(), "security", "Jeton CSRF invalide", result="denied", severity="suspect",
                  username=g.user["username"] if g.get("user") else None, ip=client_ip())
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
