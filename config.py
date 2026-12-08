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
            value = value.strip()
            if value[:1] in ('"', "'"):
                value = value[1:].split(value[0], 1)[0]          # valeur entre guillemets : gardée telle quelle
            else:
                value = value.split(" #", 1)[0].strip()           # commentaire en fin de ligne ignoré
            os.environ.setdefault(key.strip(), value)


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

    # Derrière un proxy (nginx sur le serveur AWS) : faire confiance aux en-têtes X-Forwarded-*
    # pour connaître la vraie IP du visiteur et le protocole (https). NE PAS activer sans proxy.
    TRUST_PROXY = _bool("TRUST_PROXY", False)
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

    # --- Création initiale contrôlée (premier lancement uniquement) -----
    # Le premier super-administrateur est défini par le serveur, jamais par un formulaire public.
    SEED_ADMIN_EMAIL = os.environ.get("SEED_ADMIN_EMAIL", "admin@securehome.local")
    SEED_ADMIN_PHONE = os.environ.get("SEED_ADMIN_PHONE", "+212600000001")
    SEED_ADMIN_PASSWORD = os.environ.get("SEED_ADMIN_PASSWORD", "Admin@2026!")
    SEED_USER_EMAIL = os.environ.get("SEED_USER_EMAIL", "user@securehome.local")
    SEED_USER_PASSWORD = os.environ.get("SEED_USER_PASSWORD", "User@2026!")
    SEED_TITRE_FONCIER = os.environ.get("SEED_TITRE_FONCIER", "TF-DEMO-2026/01")   # maison de démonstration

    # --- Données sensibles ------------------------------------------------
    # Clé Fernet (chiffrement des titres fonciers et justificatifs). Générée dans
    # instance/data.key si absente (développement). En production : variable d'env.
    DATA_ENCRYPTION_KEY = os.environ.get("DATA_ENCRYPTION_KEY", "")
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024           # taille max d'une requête (justificatif ≤ 5 Mo)
    UPLOAD_DIR = os.environ.get("UPLOAD_DIR", os.path.join(BASE_DIR, "instance", "justificatifs"))

    # URL de l'application utilisée dans les liens envoyés par e-mail. Pour ouvrir ces liens depuis
    # un téléphone, mettre l'adresse du PC sur le réseau local (ex. http://192.168.1.5:5000) et HOST=0.0.0.0.
    # Vide → adresse avec laquelle la page d'inscription a été ouverte.
    APP_BASE_URL = os.environ.get("APP_BASE_URL", "").rstrip("/")
    # Adresse du PC sur le Wi-Fi (ex. http://192.168.1.5:5000) : second lien, pour ouvrir l'e-mail sur un téléphone.
    APP_LAN_URL = os.environ.get("APP_LAN_URL", "").rstrip("/")

    # --- E-mail -----------------------------------------------------------
    # Sans serveur SMTP configuré, les e-mails sont déposés dans la « boîte de développement ».
    MAIL_SMTP_HOST = os.environ.get("MAIL_SMTP_HOST", "")
    MAIL_SMTP_PORT = int(os.environ.get("MAIL_SMTP_PORT", 587))
    MAIL_SMTP_USER = os.environ.get("MAIL_SMTP_USER", "")
    MAIL_SMTP_PASSWORD = os.environ.get("MAIL_SMTP_PASSWORD", "")
    MAIL_FROM = os.environ.get("MAIL_FROM", "SecureHome <no-reply@securehome.local>")
    # Boîte de développement consultable sur /dev/boite (localhost uniquement). À désactiver en production.
    DEV_OUTBOX = _bool("DEV_OUTBOX", True)

    # Alertes de sécurité aussi envoyées par e-mail (Gmail via SMTP) aux administrateurs vérifiés.
    ALERT_EMAIL = _bool("ALERT_EMAIL", True)

    # --- WhatsApp ---------------------------------------------------------
    # disabled | dry_run (mode test : rien n'est envoyé) | twilio | meta (WhatsApp Cloud API)
    WHATSAPP_PROVIDER = os.environ.get("WHATSAPP_PROVIDER", "dry_run")
    TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
    TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
    TWILIO_WHATSAPP_FROM = os.environ.get("TWILIO_WHATSAPP_FROM", "")     # ex. whatsapp:+14155238886
    META_WA_TOKEN = os.environ.get("META_WA_TOKEN", "")
    META_WA_PHONE_NUMBER_ID = os.environ.get("META_WA_PHONE_NUMBER_ID", "")
    META_WA_TEMPLATE = os.environ.get("META_WA_TEMPLATE", "")             # modèle approuvé (5 variables)
    META_WA_OTP_TEMPLATE = os.environ.get("META_WA_OTP_TEMPLATE", "")     # modèle d'authentification
    META_WA_LANG = os.environ.get("META_WA_LANG", "fr")
