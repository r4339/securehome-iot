"""
Alertes de sécurité et notifications WhatsApp.

    raise_alert()  ← appelé par le hub IoT, l'authentification et la couche sécurité
        │  1. journalise l'événement (table events) → visible dans le dashboard
        │  2. applique les règles : type activé ? gravité suffisante ? délai anti-spam ?
        │     plafond horaire par administrateur ?
        ▼
    table notifications (statut « en_attente »)
        ▼  thread d'envoi (toutes les 2 s, 3 tentatives max)
    Fournisseur : dry_run (mode test) | twilio | meta (WhatsApp Cloud API)
        ▼
    statut « envoyee » / « echouee » / « mode_test » + identifiant du fournisseur

Destinataires : UNIQUEMENT les administrateurs actifs, dont le numéro de téléphone a
été vérifié, qui acceptent les alertes WhatsApp et — pour une alerte liée à un
dispositif — qui ont une autorisation valide sur la maison concernée.

Les clés API restent côté serveur (variables d'environnement), jamais dans le frontend.
"""
import base64
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import smtplib
from email.message import EmailMessage

from .crypto import mask_email, mask_phone
from .db import connect, log_event, now_iso

log = logging.getLogger("securehome.notifications")

SEVERITY_RANK = {"faible": 0, "moyen": 1, "critique": 2}
SEVERITY_LABEL = {"faible": "Faible", "moyen": "Moyen", "critique": "Critique"}
# Niveau d'affichage dans le journal du dashboard
EVENT_SEVERITY = {"faible": "normal", "moyen": "suspect", "critique": "suspect"}
DENIED_TYPES = {"commande_non_authentifiee", "connexion_non_autorisee", "echecs_multiples"}


# ===================================================================== Fournisseurs
class DryRunProvider:
    """Mode test : aucun message ne part. Le statut affiché est « mode_test »,
    jamais « envoyée », pour ne pas tromper l'utilisateur."""
    name = "dry_run"

    def send(self, phone, text, fields):
        return "mode_test", None, None


class TwilioProvider:
    """Twilio — API Messages avec le canal WhatsApp (fournisseur officiel Meta)."""
    name = "twilio"

    def __init__(self, cfg):
        self.sid, self.token, self.sender = cfg["TWILIO_ACCOUNT_SID"], cfg["TWILIO_AUTH_TOKEN"], cfg["TWILIO_WHATSAPP_FROM"]
        if not (self.sid and self.token and self.sender):
            raise ValueError("Configuration Twilio incomplète (TWILIO_ACCOUNT_SID / AUTH_TOKEN / WHATSAPP_FROM)")

    def send(self, phone, text, fields):
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.sid}/Messages.json"
        data = urllib.parse.urlencode({"From": self.sender, "To": f"whatsapp:{phone}", "Body": text}).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{self.sid}:{self.token}".encode()).decode())
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                body = json.loads(r.read().decode())
                return "envoyee", body.get("sid"), None
        except urllib.error.HTTPError as e:
            return "echouee", None, f"HTTP {e.code} : {e.read().decode()[:200]}"
        except (urllib.error.URLError, TimeoutError) as e:
            return "echouee", None, f"Réseau : {e}"


class MetaProvider:
    """WhatsApp Business Platform — Cloud API (Meta).
    Hors fenêtre de 24 h, un message initié par l'entreprise doit utiliser un MODÈLE
    approuvé : META_WA_TEMPLATE doit contenir 5 variables {{1}}…{{5}}
    (type, date, dispositif, description, gravité)."""
    name = "meta"

    def __init__(self, cfg):
        self.token, self.phone_id = cfg["META_WA_TOKEN"], cfg["META_WA_PHONE_NUMBER_ID"]
        self.template, self.otp_template, self.lang = cfg["META_WA_TEMPLATE"], cfg["META_WA_OTP_TEMPLATE"], cfg["META_WA_LANG"]
        if not (self.token and self.phone_id):
            raise ValueError("Configuration Meta incomplète (META_WA_TOKEN / META_WA_PHONE_NUMBER_ID)")

    def send(self, phone, text, fields):
        to = phone.lstrip("+")
        if fields.get("otp") and self.otp_template:
            body = {"messaging_product": "whatsapp", "to": to, "type": "template",
                    "template": {"name": self.otp_template, "language": {"code": self.lang},
                                 "components": [{"type": "body", "parameters": [{"type": "text", "text": fields["otp"]}]},
                                                {"type": "button", "sub_type": "url", "index": "0",
                                                 "parameters": [{"type": "text", "text": fields["otp"]}]}]}}
        elif self.template and not fields.get("otp"):
            params = [fields.get(k, "—") for k in ("type", "date", "dispositif", "description", "gravite")]
            body = {"messaging_product": "whatsapp", "to": to, "type": "template",
                    "template": {"name": self.template, "language": {"code": self.lang},
                                 "components": [{"type": "body", "parameters": [{"type": "text", "text": str(p)[:300]}
                                                                                for p in params]}]}}
        else:
            body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}}
        req = urllib.request.Request(f"https://graph.facebook.com/v21.0/{self.phone_id}/messages",
                                     data=json.dumps(body).encode(), method="POST")
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                res = json.loads(r.read().decode())
                return "envoyee", (res.get("messages") or [{}])[0].get("id"), None
        except urllib.error.HTTPError as e:
            return "echouee", None, f"HTTP {e.code} : {e.read().decode()[:200]}"
        except (urllib.error.URLError, TimeoutError) as e:
            return "echouee", None, f"Réseau : {e}"


def make_provider(cfg):
    name = cfg["WHATSAPP_PROVIDER"]
    if name == "twilio":
        return TwilioProvider(cfg)
    if name == "meta":
        return MetaProvider(cfg)
    if name == "disabled":
        return None
    return DryRunProvider()


# ===================================================================== Notifier
class Notifier:
    def __init__(self, app):
        self.cfg = app.config
        self.db_path = app.config["DATABASE"]
        self.dev_outbox = app.config["DEV_OUTBOX"]
        try:
            self.provider = make_provider(app.config)
            self.provider_error = None
        except ValueError as e:              # configuration incomplète → on reste en mode test
            log.error("WhatsApp : %s — passage en mode test", e)
            self.provider, self.provider_error = DryRunProvider(), str(e)
        # Canal e-mail (Gmail…) : actif si ALERT_EMAIL=true. Sans SMTP configuré → boîte de développement.
        self.email_enabled = app.config["ALERT_EMAIL"]
        self.smtp_ready = bool(app.config["MAIL_SMTP_HOST"])
        self.lock = threading.Lock()
        self._cooldown = {}                  # (type, dispositif) → {"last": ts, "suppressed": n}
        self._stop = threading.Event()

    @property
    def provider_name(self):
        return self.provider.name if self.provider else "disabled"

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="whatsapp-sender").start()

    # ------------------------------------------------------------------ alertes
    def raise_alert(self, conn, alert_type, description, device_key=None, username=None, ip=None,
                    gravite=None, simulated=False):
        """Journalise une alerte de sécurité et prépare les notifications WhatsApp."""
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
            log.exception("Mise en file WhatsApp impossible")
        return event_id

    def _param(self, conn, key, default):
        row = conn.execute("SELECT valeur FROM parametres WHERE cle=?", (key,)).fetchone()
        return row["valeur"] if row else default

    @property
    def channels(self):
        """Canaux d'alerte actifs : WhatsApp (si un fournisseur est configuré) et/ou e-mail."""
        ch = []
        if self.provider is not None:
            ch.append("whatsapp")
        if self.email_enabled:
            ch.append("email")
        return ch

    def _recipients(self, conn, device_key, canal="whatsapp"):
        # WhatsApp : numéro ET e-mail vérifiés ; e-mail : adresse vérifiée. Toujours compte actif.
        cond = (" AND a.telephone_verified=1 AND a.email_verified=1 AND a.whatsapp_alertes=1" if canal == "whatsapp"
                else " AND a.email_verified=1 AND a.email_alertes=1")
        base = "SELECT a.admin_id, a.telephone, a.email FROM administrateurs a WHERE a.statut='actif'" + cond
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
            if not rule["whatsapp"]:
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
                if canal == "whatsapp":
                    dest, provider = mask_phone(r["telephone"]), self.provider_name
                else:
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
                    "SELECT n.*, a.telephone, a.email FROM notifications n JOIN administrateurs a ON a.admin_id=n.admin_id"
                    " WHERE n.statut='en_attente' ORDER BY n.id LIMIT 20").fetchall()
                for n in rows:
                    payload = json.loads(n["message"])
                    if n["canal"] == "email":
                        statut, pid, err = self._send_email(n["email"], payload["fields"], payload["text"])
                    elif self.provider is not None:
                        statut, pid, err = self.provider.send(n["telephone"], payload["text"], payload["fields"])
                    else:
                        statut, pid, err = "echouee", None, "Canal WhatsApp désactivé"
                    tries = n["tentatives"] + 1
                    if statut == "echouee" and tries < 3:
                        statut = "en_attente"          # nouvel essai au prochain passage
                    conn.execute("UPDATE notifications SET statut=?, tentatives=?, fournisseur_id=?, erreur=?,"
                                 " envoyee_le=? WHERE id=?",
                                 (statut, tries, pid, err, now_iso() if statut in ("envoyee", "mode_test") else None,
                                  n["id"]))
                    if statut == "mode_test" and self.dev_outbox:
                        email = n["canal"] == "email"
                        conn.execute("INSERT INTO boite_dev (ts, canal, destinataire, sujet, corps) VALUES (?,?,?,?,?)",
                                     (now_iso(), n["canal"], n["email"] if email else mask_phone(n["telephone"]),
                                      f"Alerte {'e-mail' if email else 'WhatsApp'} (mode test)", payload["text"]))
                    conn.commit()
            except Exception:
                log.exception("Erreur du thread d'envoi WhatsApp")
            self._stop.wait(2)

    def send_otp(self, conn, phone, code):
        """Code de vérification du numéro de téléphone, par WhatsApp (ou boîte de dev en mode test)."""
        text = f"SecureHome : votre code de vérification est {code}. Il expire dans 10 minutes. Ne le communiquez à personne."
        if self.provider is None or self.provider.name == "dry_run":
            conn.execute("INSERT INTO boite_dev (ts, canal, destinataire, sujet, corps) VALUES (?,?,?,?,?)",
                         (now_iso(), "whatsapp", mask_phone(phone), "Code de vérification (mode test)", text))
            conn.commit()
            return "mode_test"
        statut, _pid, err = self.provider.send(phone, text, {"otp": code})
        if err:
            log.error("Envoi du code OTP impossible : %s", err)
        return statut
