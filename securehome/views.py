"""
Routes des pages HTML. Les pages sont des "coquilles" rendues côté serveur ;
les données sont chargées par JavaScript via l'API protégée.
Les pages réservées sont, elles aussi, protégées côté serveur (pas seulement masquées).
"""
from flask import Blueprint, abort, current_app, g, redirect, render_template, request, url_for

from .db import get_db
from .security import permission_required

bp = Blueprint("views", __name__)


@bp.get("/")
def index():
    if g.get("user"):
        from .auth import home_for
        return redirect(home_for(g.user))
    return redirect(url_for("auth.login"))


@bp.get("/espace")
@permission_required("account:self")
def espace():
    """Espace personnel : informations du compte, maison(s) accessible(s), raccourcis."""
    return render_template("espace.html", page="espace")


@bp.get("/dev/boite")
def dev_outbox():
    """Boîte d'envoi de DÉVELOPPEMENT : e-mails et codes qui auraient été envoyés.
    Disponible uniquement si DEV_OUTBOX=true ET depuis la machine locale."""
    if not current_app.config["DEV_OUTBOX"] or request.remote_addr not in ("127.0.0.1", "::1"):
        abort(404)
    rows = get_db().execute("SELECT * FROM boite_dev ORDER BY id DESC LIMIT 60").fetchall()
    return render_template("dev_outbox.html", rows=rows)


@bp.get("/dashboard")
@permission_required("dashboard:view")
def dashboard():
    return render_template("dashboard.html", page="dashboard")


@bp.get("/devices")
@permission_required("devices:view")
def devices():
    return render_template("devices.html", page="devices")


@bp.get("/house")
@permission_required("devices:view")
def house():
    """Jumeau numérique 3D de la maison (module Three.js)."""
    return render_template("house.html", page="house")


@bp.get("/security")
@permission_required("security:view")
def security():
    return render_template("security.html", page="security")


@bp.get("/users")
@permission_required("users:manage")
def users():
    return render_template("users.html", page="users")


@bp.get("/logs")
@permission_required("logs:view")
def logs():
    return render_template("logs.html", page="logs")
