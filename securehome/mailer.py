"""
Envoi d'e-mails (vérification d'adresse, décisions sur les demandes).

- Avec MAIL_SMTP_HOST configuré : envoi réel en SMTP + STARTTLS.
- Sinon (développement) : le message est déposé dans la « boîte de développement »
  (table boite_dev, consultable sur /dev/boite en local). Aucun e-mail n'est
  prétendu « envoyé ».
"""
import logging
import smtplib
from email.message import EmailMessage

from flask import current_app

from .db import now_iso

log = logging.getLogger("securehome.mail")


def send_email(conn, to: str, subject: str, body: str) -> str:
    cfg = current_app.config
    if cfg["MAIL_SMTP_HOST"]:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = cfg["MAIL_FROM"], to, subject
        msg.set_content(body)
        try:
            with smtplib.SMTP(cfg["MAIL_SMTP_HOST"], cfg["MAIL_SMTP_PORT"], timeout=10) as s:
                s.starttls()
                if cfg["MAIL_SMTP_USER"]:
                    s.login(cfg["MAIL_SMTP_USER"], cfg["MAIL_SMTP_PASSWORD"])
                s.send_message(msg)
            return "envoye"
        except (smtplib.SMTPException, OSError) as e:
            log.error("Échec SMTP vers %s : %s", to, e)
            return "echec"
    conn.execute("INSERT INTO boite_dev (ts, canal, destinataire, sujet, corps) VALUES (?,?,?,?,?)",
                 (now_iso(), "email", to, subject, body))
    conn.commit()
    return "boite_dev"
