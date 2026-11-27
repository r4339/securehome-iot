"""
Configuration centrale de la plateforme SecureHome IoT.

Toutes les valeurs sensibles peuvent être surchargées par des variables
d'environnement (fichier .env ou variables système). Ne jamais committer
de vraies clés dans le dépôt.
"""
import os
import secrets
from datetime import timedelta

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _load_dotenv(path: str) -> None:
    """Charge un fichier .env simple (CLE=valeur) sans dépendance externe.
    Les variables déjà définies dans le système restent prioritaires."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(os.path.join(BASE_DIR, ".env"))


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Config:
    # --- Flask / sessions -------------------------------------------------
    # Clé de signature des cookies de session. En production : variable d'env.
    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

    SESSION_COOKIE_NAME = "shs_session"
    SESSION_COOKIE_HTTPONLY = True          # inaccessible au JavaScript (anti-XSS)
    SESSION_COOKIE_SAMESITE = "Strict"      # anti-CSRF complémentaire
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)  # True derrière HTTPS
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=int(os.environ.get("SESSION_MINUTES", 30)))
    SESSION_IDLE_TIMEOUT = int(os.environ.get("SESSION_IDLE_SECONDS", 15 * 60))

    # --- Base de données --------------------------------------------------
    DATABASE = os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "instance", "smarthome.db"))

    # --- Protection contre la force brute --------------------------------
    MAX_FAILED_LOGINS = int(os.environ.get("MAX_FAILED_LOGINS", 5))
    LOCKOUT_MINUTES = int(os.environ.get("LOCKOUT_MINUTES", 5))

    # --- Dispositifs ------------------------------------------------------
    # Un dispositif est considéré "connecté" uniquement si un heartbeat
    # confirmé a été reçu dans cette fenêtre (secondes).
    DEVICE_ONLINE_TIMEOUT = int(os.environ.get("DEVICE_ONLINE_TIMEOUT", 30))
    # Délai max d'acquittement d'une commande avant de la marquer "timeout".
    COMMAND_ACK_TIMEOUT = int(os.environ.get("COMMAND_ACK_TIMEOUT", 10))

    # Mode simulation : actif tant que l'ESP32 réel n'est pas branché.
    SIMULATION_MODE = _bool("SIMULATION_MODE", True)

    # Clé partagée HMAC-SHA256 entre la plateforme et l'ESP32 / Node-RED.
    # Elle signe chaque commande et chaque télémétrie (intégrité + anti-rejeu).
    DEVICE_HMAC_KEY = os.environ.get("DEVICE_HMAC_KEY", "change-me-device-shared-secret")
    # Tolérance d'horodatage pour l'anti-rejeu (secondes).
    HMAC_MAX_SKEW = int(os.environ.get("HMAC_MAX_SKEW", 60))

    # --- MQTT -------------------------------------------------------------
    MQTT_ENABLED = _bool("MQTT_ENABLED", False)
    MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
    MQTT_PORT = int(os.environ.get("MQTT_PORT", 8883))
    MQTT_USERNAME = os.environ.get("MQTT_USERNAME", "platform")
    MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD", "")
    MQTT_TLS = _bool("MQTT_TLS", True)
    MQTT_CA_CERT = os.environ.get("MQTT_CA_CERT", "")  # chemin vers le certificat CA
    MQTT_BASE_TOPIC = os.environ.get("MQTT_BASE_TOPIC", "securehome")

    # --- Comptes de démonstration (créés au premier lancement) ----------
    SEED_ADMIN_PASSWORD = os.environ.get("SEED_ADMIN_PASSWORD", "Admin@2026!")
    SEED_USER_PASSWORD = os.environ.get("SEED_USER_PASSWORD", "User@2026!")
