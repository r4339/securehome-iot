"""
Fabrique d'application Flask — SecureHome IoT.
"""
import logging

from flask import Flask, g, jsonify, redirect, render_template, request, url_for

from config import Config

from . import api, auth, views
from .db import close_db, init_db
from .devices import DeviceHub
from .security import (ROLE_LABELS, apply_security_headers, csrf_token, has_permission,
                       load_current_user, verify_csrf)


def create_app(config_class=Config, start_hub: bool = True) -> Flask:
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.from_object(config_class)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    init_db(app)
    app.teardown_appcontext(close_db)

    # Hub des dispositifs (simulation ou MQTT)
    hub = DeviceHub(app)
    app.extensions["device_hub"] = hub
    if start_hub:
        hub.start()

    # Chaîne de sécurité exécutée avant CHAQUE requête
    @app.before_request
    def _security_chain():
        load_current_user()
        if g.get("session_expired") and not request.path.startswith(("/api/", "/static/", "/login")):
            return redirect(url_for("auth.login", expired=1))
        return verify_csrf()

    app.after_request(apply_security_headers)

    # Variables disponibles dans tous les templates
    @app.context_processor
    def _inject():
        user = g.get("user")
        return {
            "current_user": user,
            "role_label": ROLE_LABELS.get(user["role"]) if user else None,
            "can": (lambda perm: bool(user) and has_permission(user["role"], perm)),
            "csrf_token": csrf_token,
            "simulation": app.config["SIMULATION_MODE"],
        }

    app.register_blueprint(auth.bp)
    app.register_blueprint(views.bp)
    app.register_blueprint(api.bp)

    # Pages d'erreur cohérentes avec le design
    def _error(code, title, message):
        def handler(_e):
            if request.path.startswith("/api/"):
                resp = jsonify({"ok": False, "error": message})
                resp.status_code = code
                return resp
            return render_template("error.html", code=code, title=title, message=message), code
        return handler

    app.register_error_handler(400, _error(400, "Requête invalide", "La requête n'a pas pu être traitée."))
    app.register_error_handler(403, _error(403, "Accès refusé",
                                           "Votre rôle ne vous autorise pas à accéder à cette ressource. "
                                           "Cette tentative a été journalisée."))
    app.register_error_handler(404, _error(404, "Page introuvable", "La ressource demandée n'existe pas."))
    app.register_error_handler(405, _error(405, "Méthode non autorisée", "Méthode HTTP non autorisée."))
    app.register_error_handler(500, _error(500, "Erreur interne", "Une erreur inattendue est survenue."))
    return app
