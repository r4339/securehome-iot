"""
Routes des pages HTML. Les pages sont des "coquilles" rendues côté serveur ;
les données sont chargées par JavaScript via l'API protégée.
Les pages réservées sont, elles aussi, protégées côté serveur (pas seulement masquées).
"""
from flask import Blueprint, redirect, render_template, url_for

from .security import permission_required

bp = Blueprint("views", __name__)


@bp.get("/")
def index():
    return redirect(url_for("views.dashboard"))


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
