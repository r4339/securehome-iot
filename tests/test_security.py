"""
Tests automatisés des exigences de sécurité de la plateforme.

Lancement :  python -m pytest -v
"""
import re
import time

import pytest

from config import Config
from securehome import create_app
from securehome.security import sign_payload, verify_payload

ADMIN, USER = "admin@securehome.local", "user@securehome.local"


@pytest.fixture()
def app(tmp_path):
    class TestConfig(Config):
        DATABASE = str(tmp_path / "test.db")
        SECRET_KEY = "test-secret"
        UPLOAD_DIR = str(tmp_path / "docs")
        # Les tests n'envoient JAMAIS de vrai e-mail ni de WhatsApp, quel que soit le contenu du .env
        MAIL_SMTP_HOST = ""
        WHATSAPP_PROVIDER = "dry_run"
        DEV_OUTBOX = True

    app = create_app(TestConfig)
    # Attendre le premier heartbeat de l'ESP32 virtuel
    deadline = time.time() + 5
    with app.test_client() as c:
        while time.time() < deadline:
            login(c, ADMIN, "Admin@2026!")
            if all(d["online"] for d in c.get("/api/devices").get_json()["devices"]):
                break
            time.sleep(0.3)
    return app


def login(client, username, password):
    html = client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    return client.post("/login", data={"email": username, "password": password, "csrf_token": token})


def csrf(client):
    html = client.get("/dashboard").get_data(as_text=True)
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def logged_in(app, username, password):
    c = app.test_client()
    assert login(c, username, password).status_code == 302
    return c, {"X-CSRF-Token": csrf(c)}


# --------------------------------------------------------------------------- Authentification
def test_unauthenticated_cannot_command_device(app):
    c = app.test_client()
    r = c.post("/api/devices/led/command", json={"action": "on"})
    assert r.status_code == 401


def test_unauthenticated_pages_redirect_to_login(app):
    r = app.test_client().get("/dashboard")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_wrong_password_is_rejected_with_generic_message(app):
    r = login(app.test_client(), ADMIN, "mauvais")
    assert r.status_code == 200
    assert "Adresse e-mail ou mot de passe incorrect" in r.get_data(as_text=True)


def test_account_locked_after_repeated_failures(app):
    c = app.test_client()
    for _ in range(app.config["MAX_FAILED_LOGINS"]):
        login(c, USER, "mauvais")
    r = login(c, USER, "User@2026!")  # bon mot de passe, mais compte verrouillé
    assert "verrouillé" in r.get_data(as_text=True)


def test_passwords_are_hashed(app):
    from securehome.db import connect
    conn = connect(app.config["DATABASE"])
    hashes = [r[0] for r in conn.execute("SELECT password_hash FROM administrateurs UNION ALL SELECT password_hash FROM utilisateurs")]
    conn.close()
    assert all(h.startswith(("scrypt:", "pbkdf2:")) for h in hashes)
    assert "Admin@2026!" not in "".join(hashes)


# --------------------------------------------------------------------------- RBAC
def test_standard_user_cannot_open_door(app):
    c, h = logged_in(app, USER, "User@2026!")
    r = c.post("/api/devices/door/command", json={"action": "open"}, headers=h)
    assert r.status_code == 403


def test_standard_user_cannot_access_admin_areas(app):
    c, _ = logged_in(app, USER, "User@2026!")
    assert c.get("/security").status_code == 403
    assert c.get("/users").status_code == 403
    assert c.get("/api/users").status_code == 403
    assert c.get("/api/security").status_code == 403


def test_standard_user_only_sees_own_logs(app):
    c, _ = logged_in(app, USER, "User@2026!")
    items = c.get("/api/logs?size=100").get_json()["items"]
    assert all(e["username"] == USER for e in items)


def test_denied_access_is_logged(app):
    c, h = logged_in(app, USER, "User@2026!")
    c.post("/api/devices/door/command", json={"action": "open"}, headers=h)
    a, _ = logged_in(app, ADMIN, "Admin@2026!")
    items = a.get(f"/api/logs?result=denied&user={USER}").get_json()["items"]
    assert any("door" == e["device_key"] for e in items)


# --------------------------------------------------------------------------- CSRF / validation
def test_command_without_csrf_token_is_rejected(app):
    c, _ = logged_in(app, ADMIN, "Admin@2026!")
    assert c.post("/api/devices/led/command", json={"action": "on"}).status_code == 400


def test_unknown_action_is_rejected(app):
    c, h = logged_in(app, ADMIN, "Admin@2026!")
    r = c.post("/api/devices/led/command", json={"action": "rm -rf"}, headers=h)
    assert r.status_code == 400


def test_weak_password_is_refused(app):
    c, h = logged_in(app, ADMIN, "Admin@2026!")
    r = c.post("/api/users", json={"username": "bob", "full_name": "Bob", "role": "user", "password": "1234"},
               headers=h)
    assert r.status_code == 400


# --------------------------------------------------------------------------- Dispositifs
def test_command_is_confirmed_by_device(app):
    c, h = logged_in(app, USER, "User@2026!")
    r = c.post("/api/devices/led/command", json={"action": "on"}, headers=h)
    assert r.status_code == 200
    cmd_id = r.get_json()["command"]["id"]
    for _ in range(20):
        time.sleep(0.2)
        if c.get(f"/api/commands/{cmd_id}").get_json()["command"]["status"] == "acked":
            break
    led = next(d for d in c.get("/api/devices").get_json()["devices"] if d["key"] == "led")
    assert led["state"]["power"] == "on"


def test_security_headers_present(app):
    r = app.test_client().get("/login")
    assert "Content-Security-Policy" in r.headers
    assert r.headers["X-Frame-Options"] == "DENY"


# --------------------------------------------------------------------------- HMAC
def test_hmac_signature_and_replay_protection():
    key = "k"
    msg = sign_payload({"type": "cmd", "device": "led", "action": "on"}, key)
    assert verify_payload(dict(msg), key, 60)[0] is True
    assert verify_payload(dict(msg), key, 60)[0] is False          # rejeu du même nonce

    forged = sign_payload({"type": "cmd", "device": "led", "action": "on"}, key)
    forged["action"] = "off"                                         # message modifié
    assert verify_payload(forged, key, 60)[0] is False

    old = sign_payload({"type": "cmd", "ts": int(time.time()) - 3600}, key)
    assert verify_payload(old, key, 60)[0] is False                  # message périmé


def test_forged_ingest_message_is_rejected(app):
    c = app.test_client()
    r = c.post("/api/devices/ingest", json={"type": "ack", "device": "door", "sig": "0" * 64,
                                             "ts": int(time.time()), "nonce": "abc"})
    assert r.status_code == 401


# --------------------------------------------------------------------------- Maison 3D / nouveaux dispositifs
def test_house_page_requires_login(app):
    r = app.test_client().get("/house")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_house_page_available_to_both_roles(app):
    for user, pw in ((ADMIN, "Admin@2026!"), (USER, "User@2026!")):
        c, _ = logged_in(app, user, pw)
        assert c.get("/house").status_code == 200


def test_standard_user_can_control_bedroom_led(app):
    c, h = logged_in(app, USER, "User@2026!")
    assert c.post("/api/devices/led2/command", json={"action": "on"}, headers=h).status_code == 200


def test_lcd_cannot_be_commanded(app):
    c, h = logged_in(app, ADMIN, "Admin@2026!")
    assert c.post("/api/devices/lcd/command", json={"action": "on"}, headers=h).status_code == 404


def test_lcd_content_comes_from_device(app):
    c, _ = logged_in(app, ADMIN, "Admin@2026!")
    lcd = next(d for d in c.get("/api/devices").get_json()["devices"] if d["key"] == "lcd")
    assert lcd["online"] and len(lcd["state"]["line1"]) <= 16 and lcd["state"]["line1"].startswith("T:")


def test_oversized_lcd_text_is_rejected(app):
    hub = app.extensions["device_hub"]
    before = hub.stats["rejected"]
    hub.handle_device_message(sign_payload({"type": "telemetry", "device": "lcd", "line1": "X" * 40, "line2": ""},
                                           app.config["DEVICE_HMAC_KEY"]))
    assert hub.stats["rejected"] == before + 1


# --------------------------------------------------------------------------- Déploiement derrière nginx
def test_proxy_mode_uses_real_client_ip_and_https(tmp_path):
    class ProxyConfig(Config):
        DATABASE = str(tmp_path / "p.db")
        SECRET_KEY = "test-secret"
        UPLOAD_DIR = str(tmp_path / "docs")
        MAIL_SMTP_HOST = ""
        WHATSAPP_PROVIDER = "dry_run"
        TRUST_PROXY = True
        DEV_OUTBOX = True

    app = create_app(ProxyConfig, start_hub=False)
    c = app.test_client()
    # Un visiteur distant (IP transmise par nginx) n'accède pas à la boîte de développement
    assert c.get("/dev/boite", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 404
    # Les tentatives sont journalisées avec la VRAIE adresse du visiteur
    c.post("/api/devices/door/command", json={"action": "open"}, headers={"X-Forwarded-For": "203.0.113.9"})
    from securehome.db import connect
    ips = [r[0] for r in connect(app.config["DATABASE"]).execute("SELECT ip FROM events WHERE ip IS NOT NULL")]
    assert "203.0.113.9" in ips
