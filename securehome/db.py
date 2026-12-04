"""
Accès à la base SQLite : schéma, connexion par requête, données initiales.

- Toutes les requêtes SQL sont paramétrées (aucune concaténation) → pas d'injection SQL.
- Le mode WAL permet au thread de simulation / MQTT d'écrire pendant que
  les requêtes HTTP lisent.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g
from werkzeug.security import generate_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT    NOT NULL UNIQUE,
    full_name       TEXT    NOT NULL,
    password_hash   TEXT    NOT NULL,
    role            TEXT    NOT NULL CHECK (role IN ('admin', 'user')),
    active          INTEGER NOT NULL DEFAULT 1,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    last_login      TEXT,
    created_at      TEXT    NOT NULL
);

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
    protected   INTEGER NOT NULL DEFAULT 1  -- commandes signées HMAC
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

CREATE INDEX IF NOT EXISTS idx_events_ts       ON events(ts);
CREATE INDEX IF NOT EXISTS idx_readings_ts     ON sensor_readings(ts);
CREATE INDEX IF NOT EXISTS idx_attempts_ts     ON login_attempts(ts);
"""

# Inventaire des dispositifs câblés sur l'ESP32.
DEVICES = [
    ("led",    "LED d'éclairage",      "actuator", "LED 5 mm",        "Salon",       "GPIO 2",  {"power": "off"}),
    ("led2",   "LED chambre",          "actuator", "LED 5 mm",        "Chambre",     "GPIO 26", {"power": "off"}),
    ("door",   "Porte intelligente",   "actuator", "Serrure + servo", "Entrée",      "GPIO 18", {"door": "closed"}),
    ("dht11",  "Capteur DHT11",        "sensor",   "DHT11",           "Salon",       "GPIO 4",  {"temperature": None, "humidity": None}),
    ("pir",    "Détecteur PIR",        "sensor",   "HC-SR501",        "Couloir",     "GPIO 27", {"motion": False, "last_motion": None}),
    ("buzzer", "Buzzer d'alarme",      "actuator", "Buzzer actif 5V", "Entrée",      "GPIO 25", {"alarm": "off", "armed": True}),
    ("servo",  "Servo-moteur",         "actuator", "SG90",            "Entrée",      "GPIO 18", {"angle": 0, "position": "closed"}),
    ("lcd",    "Écran LCD 16×2",       "actuator", "LCD 1602 I2C",    "Salon",       "I2C 21/22", {"line1": "", "line2": ""}),
]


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


def init_db(app):
    """Crée le schéma et les données initiales si nécessaire."""
    os.makedirs(os.path.dirname(app.config["DATABASE"]), exist_ok=True)
    conn = connect(app.config["DATABASE"])
    try:
        conn.executescript(SCHEMA)

        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            ts = now_iso()
            # Mots de passe hachés (scrypt, sel aléatoire) — jamais stockés en clair.
            conn.executemany(
                "INSERT INTO users (username, full_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
                [
                    ("admin", "Administrateur Système",
                     generate_password_hash(app.config["SEED_ADMIN_PASSWORD"]), "admin", ts),
                    ("user", "Utilisateur Standard",
                     generate_password_hash(app.config["SEED_USER_PASSWORD"]), "user", ts),
                ],
            )

        for key, name, dtype, model, loc, gpio, state in DEVICES:
            conn.execute(
                "INSERT OR IGNORE INTO devices (key, name, type, model, location, gpio, state, simulated)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (key, name, dtype, model, loc, gpio, json.dumps(state),
                 1 if app.config["SIMULATION_MODE"] else 0),
            )
        # Synchronise le drapeau "simulé" avec la configuration courante.
        conn.execute("UPDATE devices SET simulated=?", (1 if app.config["SIMULATION_MODE"] else 0,))
        conn.commit()
    finally:
        conn.close()


def log_event(conn, category, action, result="info", severity="normal",
              username=None, device_key=None, ip=None, details=None):
    """Écrit une entrée dans le journal d'audit (table events)."""
    conn.execute(
        "INSERT INTO events (ts, username, device_key, category, action, result, severity, ip, details)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (now_iso(), username, device_key, category, action, result, severity, ip,
         json.dumps(details, ensure_ascii=False) if isinstance(details, (dict, list)) else details),
    )
    conn.commit()
