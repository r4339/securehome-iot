"""
Accès à la base SQLite : schéma, connexion par requête, migrations et données initiales.

- Toutes les requêtes SQL sont paramétrées (aucune concaténation) → pas d'injection SQL.
- Le mode WAL permet aux threads (ESP32 virtuel, MQTT, envoi des alertes) d'écrire
  pendant que les requêtes HTTP lisent.

Organisation des comptes (v2) :
    administrateurs ─┬─< autorisations_maison >── maisons ──< utilisateurs (maison_id)
                     ├── proprietaires ──────────────┘ (proprietaire_id)
                     └─< demandes_admin (vérification de propriété)
"""
import json
import os
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g
from werkzeug.security import generate_password_hash

from . import crypto

SCHEMA = """
-- ============================================================ Comptes
CREATE TABLE IF NOT EXISTS administrateurs (
    admin_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    nom                 TEXT NOT NULL,
    prenom              TEXT NOT NULL,
    email               TEXT NOT NULL UNIQUE COLLATE NOCASE,
    telephone           TEXT NOT NULL UNIQUE,            -- format international E.164
    password_hash       TEXT NOT NULL,                   -- scrypt + sel (jamais en clair)
    email_verified      INTEGER NOT NULL DEFAULT 0,
    telephone_verified  INTEGER NOT NULL DEFAULT 0,
    date_creation       TEXT NOT NULL,
    statut              TEXT NOT NULL DEFAULT 'en_attente'
                        CHECK (statut IN ('en_attente', 'actif', 'suspendu', 'refuse')),
    niveau              TEXT NOT NULL DEFAULT 'admin'
                        CHECK (niveau IN ('admin', 'super_admin')),   -- super_admin = vérificateur habilité
    whatsapp_alertes    INTEGER NOT NULL DEFAULT 1,
    email_alertes       INTEGER NOT NULL DEFAULT 1,
    failed_attempts     INTEGER NOT NULL DEFAULT 0,
    locked_until        TEXT,
    last_login          TEXT
);

CREATE TABLE IF NOT EXISTS utilisateurs (
    user_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    nom                 TEXT NOT NULL,
    prenom              TEXT NOT NULL,
    email               TEXT NOT NULL UNIQUE COLLATE NOCASE,
    telephone           TEXT,                            -- facultatif
    password_hash       TEXT NOT NULL,
    email_verified      INTEGER NOT NULL DEFAULT 0,
    date_creation       TEXT NOT NULL,
    statut              TEXT NOT NULL DEFAULT 'en_attente'
                        CHECK (statut IN ('en_attente', 'actif', 'suspendu', 'refuse')),
    maison_id           INTEGER REFERENCES maisons(maison_id),  -- maison attribuée par un admin
    approuve_par        INTEGER REFERENCES administrateurs(admin_id),
    failed_attempts     INTEGER NOT NULL DEFAULT 0,
    locked_until        TEXT,
    last_login          TEXT
);

-- ============================================================ Maisons et propriété
CREATE TABLE IF NOT EXISTS proprietaires (
    proprietaire_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id            INTEGER NOT NULL UNIQUE REFERENCES administrateurs(admin_id),
    date_verification   TEXT NOT NULL,
    verifie_par         INTEGER REFERENCES administrateurs(admin_id)
);

CREATE TABLE IF NOT EXISTS maisons (
    maison_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    libelle             TEXT NOT NULL,
    adresse             TEXT NOT NULL,
    titre_index         TEXT UNIQUE,          -- empreinte HMAC du titre foncier (recherche)
    titre_chiffre       TEXT,                 -- titre foncier chiffré (lecture par vérificateur)
    titre_masque        TEXT,                 -- affichage courant
    proprietaire_id     INTEGER REFERENCES proprietaires(proprietaire_id),
    statut_verification TEXT NOT NULL DEFAULT 'non_verifiee'
                        CHECK (statut_verification IN ('non_verifiee', 'verifiee', 'suspendue')),
    date_creation       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS autorisations_maison (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id            INTEGER NOT NULL REFERENCES administrateurs(admin_id),
    maison_id           INTEGER NOT NULL REFERENCES maisons(maison_id),
    type                TEXT NOT NULL CHECK (type IN ('proprietaire', 'gestionnaire')),
    statut              TEXT NOT NULL DEFAULT 'active' CHECK (statut IN ('active', 'revoquee')),
    accordee_par        INTEGER REFERENCES administrateurs(admin_id),
    date_octroi         TEXT NOT NULL,
    UNIQUE (admin_id, maison_id)
);

CREATE TABLE IF NOT EXISTS demandes_admin (
    demande_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id            INTEGER NOT NULL REFERENCES administrateurs(admin_id),
    maison_id           INTEGER REFERENCES maisons(maison_id),   -- NULL si titre inconnu
    titre_index         TEXT NOT NULL,
    titre_chiffre       TEXT NOT NULL,
    type_demande        TEXT NOT NULL CHECK (type_demande IN ('proprietaire', 'gestionnaire')),
    document_fichier    TEXT,                 -- nom aléatoire du justificatif chiffré
    document_nom        TEXT,
    document_type       TEXT,
    statut              TEXT NOT NULL DEFAULT 'en_attente'
                        CHECK (statut IN ('en_attente', 'a_examiner', 'approuvee', 'rejetee', 'suspendue')),
    controles           TEXT,                 -- résultats des contrôles automatiques (JSON)
    motif               TEXT,
    examinee_par        INTEGER REFERENCES administrateurs(admin_id),
    date_creation       TEXT NOT NULL,
    date_decision       TEXT
);

CREATE TABLE IF NOT EXISTS verifications (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    account_type        TEXT NOT NULL CHECK (account_type IN ('admin', 'user')),
    account_id          INTEGER NOT NULL,
    canal               TEXT NOT NULL CHECK (canal IN ('email', 'telephone')),
    secret_hash         TEXT NOT NULL,        -- SHA-256 du jeton / code (jamais en clair)
    expires_at          TEXT NOT NULL,
    attempts            INTEGER NOT NULL DEFAULT 0,
    used                INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL
);

-- ============================================================ Dispositifs et mesures
CREATE TABLE IF NOT EXISTS devices (
    key         TEXT PRIMARY KEY,           -- identifiant technique (led, door, ...)
    name        TEXT NOT NULL,
    type        TEXT NOT NULL,              -- actuator | sensor
    model       TEXT NOT NULL,
    location    TEXT NOT NULL,
    gpio        TEXT NOT NULL,
    state       TEXT NOT NULL DEFAULT '{}', -- dernier état CONFIRMÉ par le dispositif (JSON)
    last_seen   TEXT,                       -- dernier heartbeat confirmé
    simulated   INTEGER NOT NULL DEFAULT 1,
    protected   INTEGER NOT NULL DEFAULT 1, -- commandes signées HMAC
    maison_id   INTEGER NOT NULL DEFAULT 1  -- maison à laquelle appartient le dispositif
);

CREATE TABLE IF NOT EXISTS sensor_readings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    temperature REAL,
    humidity    REAL,
    simulated   INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS commands (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    username    TEXT NOT NULL,
    device_key  TEXT NOT NULL,
    action      TEXT NOT NULL,
    nonce       TEXT NOT NULL UNIQUE,
    status      TEXT NOT NULL,              -- pending | acked | failed | timeout
    acked_at    TEXT
);

-- ============================================================ Journal et alertes
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    username    TEXT,
    device_key  TEXT,
    category    TEXT NOT NULL,              -- auth | command | security | sensor | system | admin
    action      TEXT NOT NULL,
    result      TEXT NOT NULL,              -- authorized | denied | info
    severity    TEXT NOT NULL,              -- normal | suspect | denied
    ip          TEXT,
    details     TEXT,
    acknowledged INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS login_attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    username    TEXT,
    ip          TEXT,
    success     INTEGER NOT NULL,
    reason      TEXT
);

CREATE TABLE IF NOT EXISTS regles_alerte (
    alert_type   TEXT PRIMARY KEY,
    libelle      TEXT NOT NULL,
    gravite      TEXT NOT NULL CHECK (gravite IN ('faible', 'moyen', 'critique')),
    whatsapp     INTEGER NOT NULL DEFAULT 1,   -- règle active : alerte envoyée pour ce type (nom historique)
    delai_min    INTEGER NOT NULL DEFAULT 10   -- anti-spam : délai minimal entre deux envois
);

CREATE TABLE IF NOT EXISTS parametres (
    cle    TEXT PRIMARY KEY,
    valeur TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT NOT NULL,
    alert_type      TEXT NOT NULL,
    gravite         TEXT NOT NULL,
    device_key      TEXT,
    description     TEXT NOT NULL,
    message         TEXT NOT NULL,
    admin_id        INTEGER NOT NULL REFERENCES administrateurs(admin_id),
    destinataire    TEXT NOT NULL,              -- numéro masqué (affichage)
    canal           TEXT NOT NULL DEFAULT 'whatsapp',
    fournisseur     TEXT NOT NULL,
    statut          TEXT NOT NULL CHECK (statut IN ('en_attente', 'envoyee', 'echouee', 'mode_test')),
    tentatives      INTEGER NOT NULL DEFAULT 0,
    fournisseur_id  TEXT,
    erreur          TEXT,
    envoyee_le      TEXT,
    event_id        INTEGER
);

-- Boîte d'envoi de développement (e-mails / codes non envoyés réellement)
CREATE TABLE IF NOT EXISTS boite_dev (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    canal        TEXT NOT NULL,
    destinataire TEXT NOT NULL,
    sujet        TEXT NOT NULL,
    corps        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_ts       ON events(ts);
CREATE INDEX IF NOT EXISTS idx_readings_ts     ON sensor_readings(ts);
CREATE INDEX IF NOT EXISTS idx_attempts_ts     ON login_attempts(ts);
CREATE INDEX IF NOT EXISTS idx_notif_ts        ON notifications(ts);
"""

# Inventaire des dispositifs câblés sur l'ESP32.
DEVICES = [
    ("led",    "LED d'éclairage",      "actuator", "LED 5 mm",        "Salon",       "GPIO 2",  {"power": "off"}),
    ("led2",   "LED chambre",          "actuator", "LED 5 mm",        "Chambre",     "GPIO 26", {"power": "off"}),
    ("door",   "Porte intelligente",   "actuator", "Serrure + servo", "Entrée",      "GPIO 18", {"door": "closed"}),
    ("dht11",  "Capteur DHT11",        "sensor",   "DHT11",           "Salon",       "GPIO 4",  {"temperature": None, "humidity": None}),
    ("pir",    "Détecteur PIR",        "sensor",   "HC-SR501",        "Entrée (extérieur)", "GPIO 27", {"motion": False, "last_motion": None}),
    ("buzzer", "Buzzer d'alarme",      "actuator", "Buzzer actif 5V", "Entrée",      "GPIO 25", {"alarm": "off", "armed": True}),
    ("servo",  "Servo-moteur",         "actuator", "SG90",            "Entrée",      "GPIO 18", {"angle": 0, "position": "closed"}),
    ("keypad", "Clavier à code",       "sensor",   "Clavier 4×4",     "Entrée (extérieur)", "GPIO 13/14/16/17 · 32/33/19/23",
     {"code_defined": False, "failures": 0}),
    ("lcd",    "Écran LCD 16×2",       "actuator", "LCD 1602 I2C",    "Salon",       "I2C 21/22", {"line1": "", "line2": ""}),
]

# Règles d'alerte par défaut : (type, libellé, gravité, délai anti-spam en minutes)
ALERT_RULES = [
    ("intrusion",                 "Intrusion potentielle",                       "critique", 5),
    ("connexion_non_autorisee",   "Tentative de connexion non autorisée",        "moyen",    15),
    ("commande_non_authentifiee", "Commande envoyée sans authentification",      "moyen",    10),
    ("anomalie_dispositif",       "Anomalie de fonctionnement d'un dispositif",  "moyen",    30),
    ("deconnexion",               "Déconnexion inattendue d'un équipement IoT",  "moyen",    15),
    ("securite",                  "Vulnérabilité / événement de sécurité",       "critique", 10),
    ("echecs_multiples",          "Plusieurs tentatives de connexion échouées",  "critique", 15),
]
DEFAULT_PARAMS = {
    "gravite_minimale": "moyen",       # en dessous : pas d'e-mail
    "max_par_heure": "10",             # plafond de messages par administrateur et par heure
    "code_essais_max": "3",            # clavier : codes erronés avant alarme
    "delai_entree_s": "30",            # délai pour saisir le code après une détection (surveillance armée)
    "blocage_clavier_min": "5",        # blocage du clavier après l'alarme
}


def now_iso() -> str:
    """Horodatage UTC ISO-8601 (précision seconde)."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_db() -> sqlite3.Connection:
    """Connexion liée à la requête HTTP courante."""
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _table_exists(conn, table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _split_name(full_name: str):
    parts = (full_name or "").strip().split(" ", 1)
    return (parts[1] if len(parts) > 1 else parts[0] or "Inconnu"), parts[0] or "Inconnu"   # (nom, prenom)


def _migrate_legacy_users(conn, app, ts):
    """Migration v1 → v2 : l'ancienne table `users` (rôle dans une colonne) est
    répartie entre `administrateurs` et `utilisateurs`. Les hachages sont conservés,
    l'identifiant devient l'adresse <ancien_identifiant>@securehome.local."""
    first_admin = True
    for r in conn.execute("SELECT * FROM users").fetchall():
        nom, prenom = _split_name(r["full_name"])
        email = f"{r['username']}@securehome.local"
        statut = "actif" if r["active"] else "suspendu"
        if r["role"] == "admin":
            phone = app.config["SEED_ADMIN_PHONE"] if first_admin else f"+999000{r['id']:06d}"
            conn.execute(
                "INSERT INTO administrateurs (nom, prenom, email, telephone, password_hash, email_verified,"
                " telephone_verified, date_creation, statut, niveau) VALUES (?,?,?,?,?,1,?,?,?,?)",
                (nom, prenom, email, phone, r["password_hash"], 1 if first_admin else 0, r["created_at"] or ts,
                 statut, "super_admin" if first_admin else "admin"))
            first_admin = False
        else:
            conn.execute(
                "INSERT INTO utilisateurs (nom, prenom, email, password_hash, email_verified, date_creation,"
                " statut, maison_id) VALUES (?,?,?,?,1,?,?,1)",
                (nom, prenom, email, r["password_hash"], r["created_at"] or ts, statut))
    conn.execute("ALTER TABLE users RENAME TO users_legacy_v1")


def _seed_accounts(conn, app, ts):
    """Création initiale CONTRÔLÉE : le premier super-administrateur vient de la
    configuration du serveur (jamais d'un formulaire public)."""
    conn.execute(
        "INSERT INTO administrateurs (nom, prenom, email, telephone, password_hash, email_verified,"
        " telephone_verified, date_creation, statut, niveau) VALUES (?,?,?,?,?,1,1,?, 'actif', 'super_admin')",
        ("Système", "Administrateur", app.config["SEED_ADMIN_EMAIL"], app.config["SEED_ADMIN_PHONE"],
         generate_password_hash(app.config["SEED_ADMIN_PASSWORD"]), ts))
    conn.execute(
        "INSERT INTO utilisateurs (nom, prenom, email, password_hash, email_verified, date_creation, statut,"
        " maison_id) VALUES (?,?,?,?,1,?, 'actif', 1)",
        ("Standard", "Utilisateur", app.config["SEED_USER_EMAIL"],
         generate_password_hash(app.config["SEED_USER_PASSWORD"]), ts))


def _create_demo_house(conn, app, ts):
    """Maison de démonstration (registre local). Le titre foncier n'est jamais stocké en clair."""
    titre = crypto.normalize_titre(app.config["SEED_TITRE_FONCIER"])
    conn.execute(
        "INSERT INTO maisons (maison_id, libelle, adresse, titre_index, titre_chiffre, titre_masque,"
        " statut_verification, date_creation) VALUES (1,?,?,?,?,?, 'verifiee', ?)",
        ("Maison de démonstration", "Adresse de démonstration", crypto.titre_index(titre),
         crypto.encrypt(titre), crypto.mask_titre(titre), ts))


def _link_demo_owner(conn, ts):
    """Rattache la maison de démonstration au premier super-administrateur (propriétaire vérifié)."""
    house = conn.execute("SELECT proprietaire_id FROM maisons WHERE maison_id=1").fetchone()
    admin = conn.execute("SELECT admin_id FROM administrateurs WHERE niveau='super_admin' AND statut='actif'"
                         " ORDER BY admin_id LIMIT 1").fetchone()
    if not house or house["proprietaire_id"] or not admin:
        return
    conn.execute("INSERT OR IGNORE INTO proprietaires (admin_id, date_verification) VALUES (?,?)",
                 (admin["admin_id"], ts))
    pid = conn.execute("SELECT proprietaire_id FROM proprietaires WHERE admin_id=?", (admin["admin_id"],)
                       ).fetchone()["proprietaire_id"]
    conn.execute("UPDATE maisons SET proprietaire_id=? WHERE maison_id=1", (pid,))
    conn.execute("INSERT OR IGNORE INTO autorisations_maison (admin_id, maison_id, type, date_octroi)"
                 " VALUES (?,1,'proprietaire',?)", (admin["admin_id"], ts))


def init_db(app):
    """Crée le schéma, applique les migrations et les données initiales si nécessaire."""
    os.makedirs(os.path.dirname(app.config["DATABASE"]), exist_ok=True)
    conn = connect(app.config["DATABASE"])
    try:
        conn.executescript(SCHEMA)
        ts = now_iso()

        # Migration : colonne maison_id sur une base créée avant la v2
        if "maison_id" not in _columns(conn, "devices"):
            conn.execute("ALTER TABLE devices ADD COLUMN maison_id INTEGER NOT NULL DEFAULT 1")
        if "email_alertes" not in _columns(conn, "administrateurs"):
            conn.execute("ALTER TABLE administrateurs ADD COLUMN email_alertes INTEGER NOT NULL DEFAULT 1")

        if conn.execute("SELECT COUNT(*) FROM maisons").fetchone()[0] == 0:
            _create_demo_house(conn, app, ts)
        if conn.execute("SELECT COUNT(*) FROM administrateurs").fetchone()[0] == 0:
            if _table_exists(conn, "users"):
                _migrate_legacy_users(conn, app, ts)
            else:
                _seed_accounts(conn, app, ts)
        _link_demo_owner(conn, ts)

        # Maison de l'ESP32 : celle de ses dispositifs existants (sinon la première maison du registre)
        row = conn.execute("SELECT maison_id FROM devices LIMIT 1").fetchone() or             conn.execute("SELECT MIN(maison_id) FROM maisons").fetchone()
        esp_house = row[0] if row and row[0] else 1
        for key, name, dtype, model, loc, gpio, state in DEVICES:
            # Insère les nouveaux dispositifs ; met à jour la fiche (nom, emplacement…) des existants
            # sans toucher à leur dernier état confirmé.
            conn.execute(
                "INSERT INTO devices (key, name, type, model, location, gpio, state, simulated, maison_id)"
                " VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET name=excluded.name,"
                " type=excluded.type, model=excluded.model, location=excluded.location, gpio=excluded.gpio",
                (key, name, dtype, model, loc, gpio, json.dumps(state),
                 1 if app.config["SIMULATION_MODE"] else 0, esp_house),
            )
        # Synchronise le drapeau "simulé" avec la configuration courante.
        conn.execute("UPDATE devices SET simulated=?", (1 if app.config["SIMULATION_MODE"] else 0,))

        conn.executemany("INSERT OR IGNORE INTO regles_alerte (alert_type, libelle, gravite, delai_min) VALUES (?,?,?,?)",
                         ALERT_RULES)
        conn.executemany("INSERT OR IGNORE INTO parametres (cle, valeur) VALUES (?,?)", DEFAULT_PARAMS.items())
        conn.commit()
    finally:
        conn.close()


def log_event(conn, category, action, result="info", severity="normal",
              username=None, device_key=None, ip=None, details=None):
    """Écrit une entrée dans le journal d'audit (table events). Retourne son id."""
    cur = conn.execute(
        "INSERT INTO events (ts, username, device_key, category, action, result, severity, ip, details)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (now_iso(), username, device_key, category, action, result, severity, ip,
         json.dumps(details, ensure_ascii=False) if isinstance(details, (dict, list)) else details),
    )
    conn.commit()
    return cur.lastrowid
