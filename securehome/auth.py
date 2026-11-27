"""
Authentification : connexion, déconnexion, verrouillage anti force brute.
"""
import time
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db, log_event, now_iso
from .security import clean_text, client_ip, csrf_token

bp = Blueprint("auth", __name__)

# Hash factice : on vérifie toujours un hash, même si l'utilisateur n'existe pas,
# pour que le temps de réponse ne révèle pas les identifiants valides.
_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")
GENERIC_ERROR = "Identifiant ou mot de passe incorrect."


def _record_attempt(db, username, success, reason):
    db.execute(
        "INSERT INTO login_attempts (ts, username, ip, success, reason) VALUES (?,?,?,?,?)",
        (now_iso(), username, client_ip(), 1 if success else 0, reason),
    )
    db.commit()


def _safe_next(target: str | None) -> str:
    """Empêche les redirections ouvertes : uniquement des chemins internes."""
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("views.dashboard")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("user"):
        return redirect(url_for("views.dashboard"))

    error = None
    info = "Votre session a expiré. Veuillez vous reconnecter." if request.args.get("expired") else None
    username = ""

    if request.method == "POST":
        db = get_db()
        username = clean_text(request.form.get("username"), 32)
        password = request.form.get("password", "")[:128]

        if not username or not password:
            error = "Veuillez renseigner l'identifiant et le mot de passe."
        else:
            user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            now = datetime.now(timezone.utc)

            # 1) Compte verrouillé ?
            if user and user["locked_until"] and datetime.fromisoformat(user["locked_until"]) > now:
                remaining = int((datetime.fromisoformat(user["locked_until"]) - now).total_seconds() // 60) + 1
                error = f"Compte temporairement verrouillé suite à plusieurs échecs. Réessayez dans {remaining} min."
                _record_attempt(db, username, False, "compte verrouillé")
                log_event(db, "auth", "Tentative sur compte verrouillé", "denied", "suspect",
                          username=username, ip=client_ip())
            else:
                valid = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
                if user and valid and user["active"]:
                    # 2) Succès : on régénère la session (anti fixation de session).
                    session.clear()
                    session.permanent = True
                    session["uid"] = user["id"]
                    session["role"] = user["role"]
                    session["login_at"] = time.time()
                    session["last_activity"] = time.time()
                    csrf_token()
                    db.execute("UPDATE users SET failed_attempts=0, locked_until=NULL, last_login=? WHERE id=?",
                               (now_iso(), user["id"]))
                    _record_attempt(db, username, True, "ok")
                    log_event(db, "auth", "Connexion réussie", "authorized", "normal",
                              username=username, ip=client_ip())
                    return redirect(_safe_next(request.args.get("next")))

                # 3) Échec
                error = GENERIC_ERROR
                reason = "compte désactivé" if (user and valid) else "identifiants invalides"
                severity = "denied"
                if user:
                    fails = user["failed_attempts"] + 1
                    locked = None
                    if fails >= current_app.config["MAX_FAILED_LOGINS"]:
                        locked = (now + timedelta(minutes=current_app.config["LOCKOUT_MINUTES"])).isoformat()
                        severity = "suspect"
                        log_event(db, "security", "Compte verrouillé (force brute suspectée)", "denied",
                                  "suspect", username=username, ip=client_ip(), details={"echecs": fails})
                        fails = 0
                    db.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                               (fails, locked, user["id"]))
                    db.commit()
                else:
                    reason = "utilisateur inconnu"
                _record_attempt(db, username, False, reason)
                log_event(db, "auth", f"Échec de connexion ({reason})", "denied", severity,
                          username=username, ip=client_ip())

    return render_template("login.html", error=error, info=info, username=username)


@bp.route("/logout", methods=["POST"])
def logout():
    if g.get("user"):
        log_event(get_db(), "auth", "Déconnexion", "info", "normal",
                  username=g.user["username"], ip=client_ip())
    session.clear()
    return redirect(url_for("auth.login"))
