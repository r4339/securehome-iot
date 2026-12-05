"""
Protection des données sensibles au repos.

- Numéro de titre foncier :
    * chiffré (Fernet = AES-128-CBC + HMAC-SHA256) pour pouvoir être relu par un vérificateur ;
    * empreinte HMAC-SHA256 à clé (« blind index ») pour la recherche et l'unicité,
      sans jamais stocker le numéro en clair ;
    * version masquée (ex. « TF-•••••/07 ») pour l'affichage courant.
- Justificatifs de propriété : fichiers chiffrés sur disque.
- Jetons et codes de vérification : seule leur empreinte SHA-256 est stockée.

La clé vient de DATA_ENCRYPTION_KEY (variable d'environnement). En développement,
si elle est absente, une clé est générée une fois dans instance/data.key
(fichier exclu de git). Perdre cette clé = perdre l'accès aux données chiffrées.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets

from cryptography.fernet import Fernet, InvalidToken

_fernet = None
_index_key = b""


def init_crypto(app):
    global _fernet, _index_key
    key = app.config.get("DATA_ENCRYPTION_KEY")
    if not key:
        path = os.path.join(os.path.dirname(app.config["DATABASE"]), "data.key")
        if os.path.exists(path):
            with open(path, "rb") as fh:
                key = fh.read().strip().decode()
        else:
            key = Fernet.generate_key().decode()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(key.encode())
    _fernet = Fernet(key.encode() if isinstance(key, str) else key)
    # Clé dérivée distincte pour l'index de recherche
    _index_key = hashlib.sha256(b"securehome-blind-index|" + base64.urlsafe_b64decode(key)).digest()


def encrypt(value: str) -> str:
    return _fernet.encrypt(value.encode()).decode()


def decrypt(token: str) -> str | None:
    try:
        return _fernet.decrypt(token.encode()).decode()
    except (InvalidToken, AttributeError):
        return None


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet.encrypt(data)


def decrypt_bytes(data: bytes) -> bytes | None:
    try:
        return _fernet.decrypt(data)
    except InvalidToken:
        return None


# ---------------------------------------------------------------- Titre foncier
TITRE_RE = re.compile(r"^[A-Z0-9][A-Z0-9/\-]{2,29}$")


def normalize_titre(value: str) -> str:
    return re.sub(r"\s+", "", (value or "")).upper()


def valid_titre(value: str) -> bool:
    return bool(TITRE_RE.match(value))


def titre_index(normalized: str) -> str:
    return hmac.new(_index_key, normalized.encode(), hashlib.sha256).hexdigest()


def mask_titre(normalized: str) -> str:
    """Garde les 3 premiers et les 3 derniers caractères."""
    if len(normalized) <= 6:
        return normalized[:1] + "•" * (len(normalized) - 1)
    return normalized[:3] + "•" * (len(normalized) - 6) + normalized[-3:]


# ---------------------------------------------------------------- Jetons / codes
def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_otp() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return "—"
    user, dom = email.split("@", 1)
    return (user[:2] + "•" * max(1, len(user) - 2)) + "@" + dom


def mask_phone(phone: str | None) -> str:
    if not phone:
        return "—"
    return phone[:4] + "•" * max(0, len(phone) - 7) + phone[-3:]
