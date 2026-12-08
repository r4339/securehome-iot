"""
Fabrique d'application Flask — SecureHome IoT.
"""
import logging

from flask import Flask, g, jsonify, redirect, render_template, request, url_for

from config import Config

from . import admin, api, auth, views
from .crypto import init_crypto
from .db import close_db, init_db
from .devices import DeviceHub
from .notifications import Notifier
from .security import (ROLE_LABELS, apply_security_headers, csrf_token, has_permission, load_current_user,
                       perm_role, verify_csrf)


def create_app(config_class=Config, start_hub: bool = True) -> Flask:
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.from_object(config_class)
    if app.config.get("TRUST_PROXY"):
        # nginx transmet l'IP réelle et le protocole : indispensable pour la journalisation, l'anti
        # force brute (par IP), les liens https:// des e-mails et la boîte de dev (localhost seulement).
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    if not __import__("os").environ.get("SECRET_KEY"):
        logging.getLogger("securehome").warning(
            "SECRET_KEY absente : clé aléatoire, toutes les sessions seront perdues au redémarrage. "
            "Définissez SECRET_KEY dans .env en production.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    init_crypto(app)                 # chiffrement des données sensibles (titres fonciers, justificatifs)
    init_db(app)
    app.teardown_appcontext(close_db)

    # Alertes de sécurité et notifications WhatsApp
    notifier = Notifier(app)
    app.extensions["notifier"] = notifier

    # Hub des dispositifs (simulation ou MQTT)
    hub = DeviceHub(app)
    app.extensions["device_hub"] = hub
    if start_hub:
        notifier.start()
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
            "role_label": ROLE_LABELS.get(perm_role(user)) if user else None,
            "can": (lambda perm: bool(user) and has_permission(user, perm)),
            "csrf_token": csrf_token,
            "simulation": app.config["SIMULATION_MODE"],
        }

    app.register_blueprint(auth.bp)
    app.register_blueprint(views.bp)
    app.register_blueprint(api.bp)
    app.register_blueprint(admin.bp)

    @app.errorhandler(413)
    def _too_large(_e):
        return render_template("error.html", code=413, title="Fichier trop volumineux",
                               message="Le justificatif ne doit pas dépasser 5 Mo."), 413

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
