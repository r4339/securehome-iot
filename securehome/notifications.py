"""
Alertes de sécurité par e-mail (Gmail ou tout serveur SMTP).

    raise_alert()  ← appelé par le hub IoT, l'authentification et la couche sécurité
        │  1. journalise l'événement (table events) → visible dans le dashboard
        │  2. applique les règles : type activé ? gravité suffisante ? délai anti-spam ?
        │     plafond horaire par administrateur ?
        ▼
    table notifications (statut « en_attente »)
        ▼  thread d'envoi (toutes les 2 s, 3 tentatives max)
    SMTP + STARTTLS (ou boîte de développement si aucun SMTP n'est configuré)
        ▼
    statut « envoyee » / « echouee » / « mode_test »

Destinataires : UNIQUEMENT les administrateurs actifs dont l'adresse e-mail est vérifiée,
qui acceptent les alertes et — pour une alerte liée à un dispositif — qui ont une
autorisation valide sur la maison concernée.

Le canal WhatsApp a été retiré : les identifiants SMTP restent côté serveur (.env).
"""
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import smtplib
from email.message import EmailMessage

from .crypto import mask_email
from .db import connect, log_event, now_iso

log = logging.getLogger("securehome.notifications")

SEVERITY_RANK = {"faible": 0, "moyen": 1, "critique": 2}
SEVERITY_LABEL = {"faible": "Faible", "moyen": "Moyen", "critique": "Critique"}
# Niveau d'affichage dans le journal du dashboard
EVENT_SEVERITY = {"faible": "normal", "moyen": "suspect", "critique": "suspect"}
DENIED_TYPES = {"commande_non_authentifiee", "connexion_non_autorisee", "echecs_multiples"}


# ===================================================================== Notifier
class Notifier:
    def __init__(self, app):
        self.cfg = app.config
        self.db_path = app.config["DATABASE"]
        self.dev_outbox = app.config["DEV_OUTBOX"]
        # Canal e-mail (Gmail…) : actif si ALERT_EMAIL=true. Sans SMTP configuré → boîte de développement.
        self.email_enabled = app.config["ALERT_EMAIL"]
        self.smtp_ready = bool(app.config["MAIL_SMTP_HOST"])
        self.lock = threading.Lock()
        self._cooldown = {}                  # (type, dispositif) → {"last": ts, "suppressed": n}
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="alert-sender").start()

    # ------------------------------------------------------------------ alertes
    def raise_alert(self, conn, alert_type, description, device_key=None, username=None, ip=None,
                    gravite=None, simulated=False):
        """Journalise une alerte de sécurité et prépare les alertes e-mail."""
        rule = conn.execute("SELECT * FROM regles_alerte WHERE alert_type=?", (alert_type,)).fetchone()
        if rule is None:
            raise ValueError(f"Type d'alerte inconnu : {alert_type}")
        gravite = gravite or rule["gravite"]
        event_id = log_event(
            conn, "security", f"{rule['libelle']} — {description}",
            "denied" if alert_type in DENIED_TYPES else "info",
            "denied" if alert_type in DENIED_TYPES else EVENT_SEVERITY[gravite],
            username=username, device_key=device_key, ip=ip,
            details={"alerte": alert_type, "gravite": gravite, "simulation": simulated})
        try:
            self._enqueue(conn, rule, gravite, description, device_key, event_id, simulated)
        except Exception:                    # une alerte ne doit jamais casser la requête en cours
            log.exception("Mise en file de l'alerte impossible")
        return event_id

    def _param(self, conn, key, default):
        row = conn.execute("SELECT valeur FROM parametres WHERE cle=?", (key,)).fetchone()
        return row["valeur"] if row else default

    @property
    def channels(self):
        """Canal d'alerte actif : e-mail uniquement (ALERT_EMAIL=true)."""
        return ["email"] if self.email_enabled else []

    def _recipients(self, conn, device_key, canal="email"):
        # Compte actif, adresse e-mail vérifiée, alertes acceptées
        base = ("SELECT a.admin_id, a.email FROM administrateurs a WHERE a.statut='actif'"
                " AND a.email_verified=1 AND a.email_alertes=1")
        if device_key:
            return conn.execute(base + " AND EXISTS (SELECT 1 FROM autorisations_maison am JOIN devices d"
                                       " ON d.maison_id=am.maison_id WHERE am.admin_id=a.admin_id"
                                       " AND am.statut='active' AND d.key=?)", (device_key,)).fetchall()
        return conn.execute(base).fetchall()

    def _enqueue(self, conn, rule, gravite, description, device_key, event_id, simulated, force=False,
                 only_admin=None):
        if not self.channels:
            return 0
        if not force:
            if not rule["whatsapp"]:         # colonne historique : « règle active » (envoi activé)
                return 0
            if SEVERITY_RANK[gravite] < SEVERITY_RANK.get(self._param(conn, "gravite_minimale", "moyen"), 1):
                return 0
            # Anti-spam : un seul message par (type, dispositif) pendant le délai de la règle
            key = (rule["alert_type"], device_key)
            with self.lock:
                cd = self._cooldown.get(key)
                if cd and time.time() - cd["last"] < rule["delai_min"] * 60:
                    cd["suppressed"] += 1
                    return 0
                suppressed = cd["suppressed"] if cd else 0
                self._cooldown[key] = {"last": time.time(), "suppressed": 0}
        else:
            suppressed = 0

        dev = conn.execute("SELECT name, location FROM devices WHERE key=?", (device_key,)).fetchone() if device_key else None
        local_now = datetime.now().astimezone()
        fields = {"type": rule["libelle"], "date": local_now.strftime("%d/%m/%Y %H:%M:%S"),
                  "dispositif": f"{dev['name']} ({dev['location']})" if dev else "—",
                  "description": description, "gravite": SEVERITY_LABEL[gravite]}
        text = (f"🚨 SecureHome — Alerte {SEVERITY_LABEL[gravite].upper()}\n"
                f"Type : {fields['type']}\nDate : {fields['date']}\nDispositif : {fields['dispositif']}\n"
                f"Description : {description}\nGravité : {fields['gravite']}")
        if suppressed:
            text += f"\n(+{suppressed} événement(s) similaire(s) regroupé(s) depuis la dernière alerte)"
        if simulated:
            text += "\n[SIMULATION — données de démonstration]"

        cap = int(self._param(conn, "max_par_heure", "10"))
        hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0).isoformat()
        n = 0
        for canal in self.channels:
            recipients = self._recipients(conn, device_key, canal)
            if only_admin is not None:
                recipients = [r for r in recipients if r["admin_id"] == only_admin]
            for r in recipients:
                sent_last_hour = conn.execute("SELECT COUNT(*) FROM notifications WHERE admin_id=? AND canal=? AND ts>=?",
                                              (r["admin_id"], canal, hour_ago)).fetchone()[0]
                if not force and sent_last_hour >= cap:
                    continue                 # plafond atteint : l'alerte reste visible dans le dashboard
                dest, provider = mask_email(r["email"]), ("smtp" if self.smtp_ready else "dev")
                conn.execute(
                    "INSERT INTO notifications (ts, alert_type, gravite, device_key, description, message, admin_id,"
                    " destinataire, canal, fournisseur, statut, event_id) VALUES (?,?,?,?,?,?,?,?,?,?, 'en_attente', ?)",
                    (now_iso(), rule["alert_type"], gravite, device_key, description,
                     json.dumps({"text": text, "fields": fields}, ensure_ascii=False), r["admin_id"],
                     dest, canal, provider, event_id))
                n += 1
        conn.commit()
        return n

    def _send_email(self, to, fields, text):
        """Alerte par e-mail (SMTP + STARTTLS, ex. Gmail). Retourne (statut, id, erreur)."""
        if not self.smtp_ready:
            return "mode_test", None, None
        msg = EmailMessage()
        msg["From"], msg["To"] = self.cfg["MAIL_FROM"], to
        msg["Subject"] = f"[SecureHome] Alerte {fields['gravite'].upper()} — {fields['type']}"
        msg.set_content(text.replace("🚨 ", "") + "\n\n— Message automatique de la plateforme SecureHome.")
        try:
            with smtplib.SMTP(self.cfg["MAIL_SMTP_HOST"], self.cfg["MAIL_SMTP_PORT"], timeout=15) as s:
                s.starttls()
                if self.cfg["MAIL_SMTP_USER"]:
                    s.login(self.cfg["MAIL_SMTP_USER"], self.cfg["MAIL_SMTP_PASSWORD"])
                s.send_message(msg)
            return "envoyee", None, None
        except (smtplib.SMTPException, OSError) as e:
            return "echouee", None, f"SMTP : {type(e).__name__} {str(e)[:150]}"

    def send_test(self, conn, admin_id):
        rule = conn.execute("SELECT * FROM regles_alerte WHERE alert_type='securite'").fetchone()
        return self._enqueue(conn, rule, "faible", "Message de test envoyé depuis la plateforme (aucun incident réel).",
                             None, None, False, force=True, only_admin=admin_id)

    # ------------------------------------------------------------------ envoi
    def _loop(self):
        conn = connect(self.db_path)
        while not self._stop.is_set():
            try:
                rows = conn.execute(
                    "SELECT n.*, a.email FROM notifications n JOIN administrateurs a ON a.admin_id=n.admin_id"
                    " WHERE n.statut='en_attente' ORDER BY n.id LIMIT 20").fetchall()
                for n in rows:
                    payload = json.loads(n["message"])
                    if n["canal"] == "email":
                        statut, pid, err = self._send_email(n["email"], payload["fields"], payload["text"])
                    else:                              # ancienne alerte WhatsApp restée en file : canal retiré
                        statut, pid, err = "echouee", None, "Canal WhatsApp retiré"
                        n = {**dict(n), "tentatives": 2}
                    tries = n["tentatives"] + 1
                    if statut == "echouee" and tries < 3:
                        statut = "en_attente"          # nouvel essai au prochain passage
                    conn.execute("UPDATE notifications SET statut=?, tentatives=?, fournisseur_id=?, erreur=?,"
                                 " envoyee_le=? WHERE id=?",
                                 (statut, tries, pid, err, now_iso() if statut in ("envoyee", "mode_test") else None,
                                  n["id"]))
                    if statut == "mode_test" and self.dev_outbox:
                        conn.execute("INSERT INTO boite_dev (ts, canal, destinataire, sujet, corps) VALUES (?,?,?,?,?)",
                                     (now_iso(), "email", n["email"], "Alerte e-mail (mode test)", payload["text"]))
                    conn.commit()
            except Exception:
                log.exception("Erreur du thread d'envoi des alertes")
            self._stop.wait(2)
