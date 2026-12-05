"""
Contrôle d'accès de l'entrée : clavier à code + délai d'entrée (comme une centrale d'alarme).

    Surveillance ARMÉE + mouvement PIR devant la porte
        → « délai d'entrée » (30 s par défaut) : pas encore d'alarme, le code est attendu.
    Bon code (dans le délai ou à tout moment)
        → surveillance désarmée, sirène coupée, porte ouverte (refermeture automatique). Aucune alerte.
    N codes erronés (3 par défaut) OU délai expiré sans bon code
        → sirène + alerte « Intrusion potentielle » (e-mail / WhatsApp), clavier bloqué quelques minutes.

Sécurité :
- le code n'est JAMAIS stocké ni journalisé en clair : seule son empreinte scrypt est conservée ;
- la saisie arrive dans un message SIGNÉ HMAC (ESP32 réel ou virtuel), puis est vérifiée côté serveur ;
- blocage après N échecs (anti force brute) ; chaque tentative est journalisée.

Toutes les méthodes sont appelées par le DeviceHub, verrou du hub DÉTENU. Elles retournent
la liste des commandes à envoyer aux dispositifs (exécutées par le hub après libération du verrou).
"""
import json
import re
import time
from datetime import datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from .db import log_event, now_iso

TRIVIAL_CODES = {"0000", "1111", "1234", "4321", "12345", "123456", "000000", "111111", "654321", "2580"}


def code_problem(code: str) -> str | None:
    """Règles d'un code d'accès acceptable (retourne un message d'erreur ou None)."""
    if not isinstance(code, str) or not re.fullmatch(r"\d{4,8}", code):
        return "Le code doit contenir 4 à 8 chiffres."
    if code in TRIVIAL_CODES or len(set(code)) == 1:
        return "Code trop facile à deviner (suite ou chiffres identiques)."
    return None


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).replace(microsecond=0).isoformat() if ts else None


class EntryControl:
    def __init__(self, hub):
        self.hub = hub
        self.failures = 0
        self.locked_until = 0.0
        self.deadline = 0.0          # fin du délai d'entrée en cours (0 = aucun)
        self.last = "pret"           # pret | ok | erreur | bloque | alarme
        self.last_at = None

    # ------------------------------------------------------------------ paramètres
    def _param(self, key, default):
        row = self.hub.conn.execute("SELECT valeur FROM parametres WHERE cle=?", (key,)).fetchone()
        return row["valeur"] if row else default

    @property
    def max_attempts(self):
        return int(self._param("code_essais_max", "3"))

    @property
    def entry_delay(self):
        return int(self._param("delai_entree_s", "30"))

    @property
    def lock_minutes(self):
        return int(self._param("blocage_clavier_min", "5"))

    def _code_hash(self):
        return self._param("code_porte_hash", "")

    def _buzzer(self):
        row = self.hub.conn.execute("SELECT state FROM devices WHERE key='buzzer'").fetchone()
        return json.loads(row["state"]) if row else {}

    # ------------------------------------------------------------------ état publié
    def persist(self):
        now = time.time()
        state = {"code_defined": bool(self._code_hash()), "failures": self.failures, "max": self.max_attempts,
                 "locked_until": _iso(self.locked_until) if self.locked_until > now else None,
                 "entry_deadline": _iso(self.deadline) if self.deadline > now else None,
                 "entry_delay": self.entry_delay, "last": self.last, "last_at": self.last_at}
        self.hub.conn.execute("UPDATE devices SET state=? WHERE key='keypad'", (json.dumps(state),))

    def reset(self):
        self.failures, self.locked_until, self.deadline, self.last = 0, 0.0, 0.0, "pret"
        self.persist()

    # ------------------------------------------------------------------ événements
    def on_motion(self, origin: str):
        """Mouvement PIR devant l'entrée."""
        buz = self._buzzer()
        if not buz.get("armed") or buz.get("alarm") == "on":
            log_event(self.hub.conn, "sensor", f"Mouvement détecté devant l'entrée ({origin})", "info", "normal",
                      device_key="pir")
            return []
        if not self.deadline:
            self.deadline = time.time() + self.entry_delay
            log_event(self.hub.conn, "security",
                      f"Mouvement devant l'entrée ({origin}) pendant la surveillance : saisie du code attendue "
                      f"({self.entry_delay} s)", "info", "suspect", device_key="pir")
            self.persist()
            self.hub.schedule(self.entry_delay + 0.3, self.hub.check_entry_deadline)
        return []

    def on_code(self, code: str, origin: str):
        """Saisie d'un code sur le clavier (validée « #»)."""
        now = time.time()
        self.last_at = now_iso()
        if self.locked_until > now:
            self.last = "bloque"
            log_event(self.hub.conn, "security", f"Saisie refusée : clavier bloqué ({origin})", "denied", "suspect",
                      device_key="keypad")
            self.persist()
            return []
        h = self._code_hash()
        if h and check_password_hash(h, code):
            self.failures, self.deadline, self.last = 0, 0.0, "ok"
            log_event(self.hub.conn, "auth", f"Code d'accès correct au clavier ({origin}) : entrée autorisée",
                      "authorized", "normal", device_key="keypad")
            self.persist()
            buz = self._buzzer()
            actions = []
            if buz.get("alarm") == "on":
                actions.append(("buzzer", "off"))
            if buz.get("armed"):
                actions.append(("buzzer", "disarm"))
            actions.append(("door", "open"))
            actions.append(("door", "close", 20))            # refermeture automatique après 20 s
            return actions

        # Mauvais code (ou aucun code configuré)
        self.failures += 1
        self.last = "erreur"
        log_event(self.hub.conn, "security",
                  f"Code erroné au clavier ({self.failures}/{self.max_attempts}, {origin})"
                  + ("" if h else " — aucun code n'est configuré"), "denied", "suspect", device_key="keypad")
        if self.failures >= self.max_attempts:
            return self._trigger(f"{self.failures} codes erronés saisis au clavier de la porte d'entrée "
                                 f"({origin}). Clavier bloqué {self.lock_minutes} min.", lock=True)
        self.persist()
        return []

    def check_deadline(self):
        """Délai d'entrée écoulé sans bon code → intrusion."""
        if self.deadline and time.time() >= self.deadline:
            buz = self._buzzer()
            if buz.get("armed") and buz.get("alarm") != "on":
                return self._trigger(f"Mouvement devant l'entrée sans saisie du bon code dans le délai de "
                                     f"{self.entry_delay} s.")
            self.deadline = 0.0
            self.persist()
        return []

    def _trigger(self, description, lock=False):
        """Sirène + alerte d'intrusion (journal + e-mail/WhatsApp selon les règles)."""
        self.deadline, self.last = 0.0, "alarme"
        if lock:
            self.locked_until = time.time() + self.lock_minutes * 60
            self.failures = 0
        self.hub.alert("intrusion", description, "keypad")
        self.persist()
        return [("buzzer", "on")]


def set_door_code(conn, code: str, attempts: int | None = None, delay: int | None = None):
    """Enregistre l'empreinte du code (jamais le code) et, si fournis, les réglages."""
    conn.execute("INSERT INTO parametres (cle, valeur) VALUES ('code_porte_hash', ?) "
                 "ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur", (generate_password_hash(code),))
    if attempts is not None:
        conn.execute("UPDATE parametres SET valeur=? WHERE cle='code_essais_max'", (str(attempts),))
    if delay is not None:
        conn.execute("UPDATE parametres SET valeur=? WHERE cle='delai_entree_s'", (str(delay),))
    conn.commit()
