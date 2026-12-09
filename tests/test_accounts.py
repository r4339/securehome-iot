"""
Tests : inscription, vérification de propriété, périmètre par maison,
alertes e-mail (anti-spam) et détection de présence simulée.

Lancement :  python -m pytest -v
"""
import io
import re
import sqlite3
import time

from test_security import ADMIN, USER, app, csrf, logged_in, login  # noqa: F401  (fixture « app » réutilisée)


def form_token(client, path):
    return re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).get_data(as_text=True)).group(1)


def db(app):
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.row_factory = sqlite3.Row
    return conn


def outbox_last(app, needle):
    """Dernier message de la boîte de développement contenant `needle`."""
    row = db(app).execute("SELECT corps FROM boite_dev WHERE corps LIKE ? ORDER BY id DESC LIMIT 1",
                          (f"%{needle}%",)).fetchone()
    return row["corps"] if row else ""


def register_user(app, email="alice@example.com"):
    c = app.test_client()
    tok = form_token(c, "/register")
    return c, c.post("/register", data={"csrf_token": tok, "prenom": "Alice", "nom": "Martin", "email": email,
                                         "password": "Alice@Secure2026", "password2": "Alice@Secure2026", "consent": "1"})


def register_admin(app, email="bob@example.com", titre="TF-DEMO-2026/01", type_demande="gestionnaire",
                   phone="+212611111111", extra=None):
    c = app.test_client()
    tok = form_token(c, "/register/admin")
    data = {"csrf_token": tok, "prenom": "Bob", "nom": "Durand", "email": email, "telephone": phone,
            "password": "Bob@Secure2026!", "password2": "Bob@Secure2026!", "titre_foncier": titre,
            "type_demande": type_demande, "declaration": "1",
            "justificatif": (io.BytesIO(b"%PDF-1.4\n% justificatif de test\n"), "titre.pdf")}
    data.update(extra or {})
    return c, c.post("/register/admin", data=data, content_type="multipart/form-data")


# --------------------------------------------------------------------------- Inscription utilisateur
def test_user_signup_requires_email_and_admin_approval(app):
    _c, r = register_user(app)
    assert r.status_code == 200
    r = login(app.test_client(), "alice@example.com", "Alice@Secure2026")
    assert r.status_code == 200 and "pas encore vérifiée" in r.get_data(as_text=True)          # e-mail non vérifié
    link = re.search(r"(/verify/email/\S+)", outbox_last(app, "alice")).group(1)
    assert app.test_client().get(link).status_code == 200
    r = login(app.test_client(), "alice@example.com", "Alice@Secure2026")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Adresse e-mail vérifiée" in html and "pas encore vérifiée" not in html
    assert "un administrateur doit valider" in html                                         # étape restante
    a, h = logged_in(app, ADMIN, "Admin@2026!")
    uid = next(u["id"] for u in a.get("/api/users").get_json()["users"] if u["email"] == "alice@example.com")
    assert a.put(f"/api/users/{uid}", json={"maison_id": 1, "statut": "actif"}, headers=h).status_code == 200
    r = login(app.test_client(), "alice@example.com", "Alice@Secure2026")
    assert r.status_code == 302 and r.headers["Location"].endswith("/espace")


def test_role_is_detected_and_redirected(app):
    assert login(app.test_client(), ADMIN, "Admin@2026!").headers["Location"].endswith("/admin")
    assert login(app.test_client(), USER, "User@2026!").headers["Location"].endswith("/espace")


def test_user_cannot_reach_admin_functions(app):
    c, h = logged_in(app, USER, "User@2026!")
    for path in ("/admin", "/admin/demandes", "/admin/notifications", "/api/admin/overview", "/api/admin/demandes",
                 "/api/admin/admins", "/api/users", "/api/admin/notifications"):
        assert c.get(path).status_code == 403, path
    assert c.post("/api/admin/maisons", json={"libelle": "X", "adresse": "Y", "titre_foncier": "TF-1"},
                  headers=h).status_code == 403


# --------------------------------------------------------------------------- Inscription administrateur
def test_public_form_cannot_grant_admin_role(app):
    register_admin(app, extra={"role": "admin", "niveau": "super_admin", "statut": "actif"})
    a = db(app).execute("SELECT niveau, statut FROM administrateurs WHERE email='bob@example.com'").fetchone()
    assert a["niveau"] == "admin" and a["statut"] == "en_attente"
    r = login(app.test_client(), "bob@example.com", "Bob@Secure2026!")
    assert r.status_code == 200 and "pas encore vérifiée" in r.get_data(as_text=True)   # non connecté


def test_unknown_land_title_is_rejected(app):
    register_admin(app, email="eve@example.com", titre="TF-INCONNU-999", phone="+212622222222")
    d = db(app).execute("SELECT d.statut FROM demandes_admin d JOIN administrateurs a ON a.admin_id=d.admin_id"
                        " WHERE a.email='eve@example.com'").fetchone()
    assert d["statut"] == "rejetee"


def test_land_title_is_never_stored_in_clear(app):
    register_admin(app)
    dump = "\n".join(str(tuple(r)) for r in db(app).execute("SELECT * FROM demandes_admin UNION ALL "
                                                              "SELECT maison_id,libelle,adresse,titre_index,titre_chiffre,"
                                                              "titre_masque,proprietaire_id,statut_verification,date_creation,"
                                                              "NULL,NULL,NULL,NULL,NULL,NULL FROM maisons"))
    assert "TF-DEMO-2026/01" not in dump


def test_full_admin_verification_flow(app):
    c, _r = register_admin(app)
    link = re.search(r"(/verify/email/\S+)", outbox_last(app, "bob")).group(1)
    page = c.get(link)
    assert page.status_code == 200 and "Adresse e-mail vérifiée" in page.get_data(as_text=True)
    assert c.get(link).status_code == 400                                   # lien à usage unique
    conn = db(app)
    req = conn.execute("SELECT demande_id, statut FROM demandes_admin ORDER BY demande_id DESC LIMIT 1").fetchone()
    assert req["statut"] == "a_examiner"
    assert login(app.test_client(), "bob@example.com", "Bob@Secure2026!").status_code == 200   # pas encore actif

    s, h = logged_in(app, ADMIN, "Admin@2026!")
    url = f"/api/admin/demandes/{req['demande_id']}/decision"
    r = s.post(url, json={"decision": "approve", "motif": "Contrôle cadastre OK"}, headers=h)
    assert r.status_code == 409                                              # justificatif non confirmé
    r = s.post(url, json={"decision": "approve", "motif": "Contrôle cadastre OK", "document_verifie": True}, headers=h)
    assert r.status_code == 409 and "téléphone" in r.get_json()["error"]     # appel de confirmation requis
    r = s.post(url, json={"decision": "approve", "motif": "Contrôle cadastre OK", "document_verifie": True,
                          "telephone_confirme": True}, headers=h)
    assert r.status_code == 200
    assert db(app).execute("SELECT telephone_verified FROM administrateurs WHERE email='bob@example.com'").fetchone()[0] == 1
    r = login(app.test_client(), "bob@example.com", "Bob@Secure2026!")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin")
    b, bh = logged_in(app, "bob@example.com", "Bob@Secure2026!")
    assert b.get("/api/devices").get_json()["devices"]                        # accès à la maison approuvée
    assert b.get("/api/admin/demandes").status_code == 403                    # pas vérificateur


def test_reviewer_cannot_approve_own_request(app):
    s, h = logged_in(app, ADMIN, "Admin@2026!")
    conn = db(app)
    aid = conn.execute("SELECT admin_id FROM administrateurs WHERE email=?", (ADMIN,)).fetchone()[0]
    conn.execute("INSERT INTO demandes_admin (admin_id, maison_id, titre_index, titre_chiffre, type_demande, statut,"
                 " date_creation) VALUES (?,1,'x','x','gestionnaire','a_examiner','2026-01-01')", (aid,))
    conn.commit()
    rid = conn.execute("SELECT MAX(demande_id) FROM demandes_admin").fetchone()[0]
    r = s.post(f"/api/admin/demandes/{rid}/decision", json={"decision": "approve", "motif": "auto", "document_verifie": True},
               headers=h)
    assert r.status_code == 403


# --------------------------------------------------------------------------- Périmètre par maison
def test_access_limited_to_authorized_house(app):
    s, h = logged_in(app, ADMIN, "Admin@2026!")
    assert s.post("/api/admin/maisons", json={"libelle": "Autre maison", "adresse": "12 rue Exemple",
                                              "titre_foncier": "TF-AUTRE-42"}, headers=h).status_code == 200
    conn = db(app)
    conn.execute("UPDATE utilisateurs SET maison_id=2 WHERE email=?", (USER,))
    conn.commit()
    c, uh = logged_in(app, USER, "User@2026!")
    assert c.get("/api/devices").get_json()["devices"] == []
    assert c.post("/api/devices/led/command", json={"action": "on"}, headers=uh).status_code == 403


# --------------------------------------------------------------------------- Alertes e-mail
def test_unauthenticated_command_triggers_email_alert_with_antispam(app):
    c = app.test_client()
    for _ in range(3):
        assert c.post("/api/devices/door/command", json={"action": "open"}).status_code == 401
    conn = db(app)
    rows = conn.execute("SELECT * FROM notifications WHERE alert_type='commande_non_authentifiee'").fetchall()
    assert len(rows) == 1                               # anti-spam : 3 tentatives → 1 message
    assert rows[0]["canal"] == "email" and "@" in rows[0]["destinataire"]
    assert rows[0]["gravite"] == "moyen"
    for _ in range(15):                                 # le thread d'envoi traite la file (mode test)
        st = conn.execute("SELECT statut FROM notifications WHERE id=?", (rows[0]["id"],)).fetchone()[0]
        if st != "en_attente":
            break
        time.sleep(0.3)
    assert st == "mode_test"                            # jamais « envoyée » sans serveur SMTP réel
    text = conn.execute("SELECT corps FROM boite_dev WHERE canal='email' AND sujet LIKE 'Alerte%' ORDER BY id DESC").fetchone()[0]
    for part in ("Type :", "Date :", "Dispositif :", "Description :", "Gravité : Moyen"):
        assert part in text


def test_no_whatsapp_channel_anymore(app):
    """WhatsApp est retiré : aucune alerte WhatsApp n'est créée, et l'e-mail non vérifié ne reçoit rien."""
    conn = db(app)
    app.test_client().post("/api/devices/led/command", json={"action": "on"})
    assert conn.execute("SELECT COUNT(*) FROM notifications WHERE canal<>'email'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM notifications WHERE canal='email'").fetchone()[0] == 1
    conn.execute("UPDATE administrateurs SET email_verified=0")
    conn.execute("DELETE FROM notifications")
    conn.commit()
    app.extensions["notifier"]._cooldown.clear()
    app.test_client().post("/api/devices/led/command", json={"action": "on"})
    assert conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0
    assert app.test_client().get("/verify/phone").status_code == 404


# --------------------------------------------------------------------------- Présence simulée
def _approach_and_wait_motion(app):
    assert app.test_client().post("/api/simulation/visitor", json={"action": "approach"}).status_code == 401
    c, h = logged_in(app, USER, "User@2026!")
    assert c.post("/api/simulation/visitor", json={"action": "approach"}, headers=h).status_code == 200
    conn = db(app)
    for _ in range(40):
        pir = conn.execute("SELECT state FROM devices WHERE key='pir'").fetchone()[0]
        if '"motion": true' in pir:
            break
        time.sleep(0.25)
    assert '"motion": true' in pir
    time.sleep(0.5)
    return c, h, conn


def _intrusions(conn):
    return conn.execute("SELECT COUNT(*) FROM events WHERE action LIKE 'Intrusion potentielle%'").fetchone()[0]


def _set_code(app, code="4826"):
    s, h = logged_in(app, ADMIN, "Admin@2026!")
    r = s.put("/api/door-code", json={"code": code, "confirm": code, "password": "Admin@2026!"}, headers=h)
    assert r.status_code == 200, r.get_json()


def _press(c, h, code):
    assert c.post("/api/simulation/keypad", json={"code": code}, headers=h).status_code == 200
    time.sleep(0.4)


def test_motion_opens_entry_delay_instead_of_immediate_alarm(app):
    _c, _h, conn = _approach_and_wait_motion(app)
    assert _intrusions(conn) == 0                                         # pas d'alarme immédiate
    kp = conn.execute("SELECT state FROM devices WHERE key='keypad'").fetchone()[0]
    assert '"entry_deadline": "' in kp                                    # le code est attendu
    assert '"alarm": "off"' in conn.execute("SELECT state FROM devices WHERE key='buzzer'").fetchone()[0]


def test_correct_code_opens_door_without_alarm(app):
    _set_code(app)
    c, h, conn = _approach_and_wait_motion(app)
    _press(c, h, "4826")
    for _ in range(20):
        door = conn.execute("SELECT state FROM devices WHERE key='door'").fetchone()[0]
        buz = conn.execute("SELECT state FROM devices WHERE key='buzzer'").fetchone()[0]
        if '"open"' in door and '"armed": false' in buz:
            break
        time.sleep(0.3)
    assert '"open"' in door and '"armed": false' in buz                   # désarmée + porte ouverte
    app.extensions["device_hub"].check_entry_deadline()
    assert _intrusions(conn) == 0                                         # aucune alerte
    assert "4826" not in "".join(r[0] for r in conn.execute("SELECT action || COALESCE(details,'') FROM events"))


def test_three_wrong_codes_trigger_alarm_and_email_alert(app):
    _set_code(app)
    c, h, conn = _approach_and_wait_motion(app)
    for code in ("1111", "2222", "3333"):
        _press(c, h, code)
    for _ in range(20):
        if '"alarm": "on"' in conn.execute("SELECT state FROM devices WHERE key='buzzer'").fetchone()[0]:
            break
        time.sleep(0.3)
    assert _intrusions(conn) == 1
    assert '"alarm": "on"' in conn.execute("SELECT state FROM devices WHERE key='buzzer'").fetchone()[0]
    mail = conn.execute("SELECT description FROM notifications WHERE alert_type='intrusion' AND canal='email'").fetchone()
    assert mail and "codes erronés" in mail[0]
    _press(c, h, "4826")                                                  # clavier bloqué : même le bon code est refusé
    assert '"locked_until": "' in conn.execute("SELECT state FROM devices WHERE key='keypad'").fetchone()[0]
    assert '"door": "closed"' in conn.execute("SELECT state FROM devices WHERE key='door'").fetchone()[0]


def test_entry_delay_expiry_triggers_intrusion(app):
    _c, _h, conn = _approach_and_wait_motion(app)
    hub = app.extensions["device_hub"]
    hub.entry.deadline = time.time() - 1                                  # délai écoulé sans code
    hub.check_entry_deadline()
    assert _intrusions(conn) == 1


def test_door_code_rules(app):
    s, h = logged_in(app, ADMIN, "Admin@2026!")
    assert s.put("/api/door-code", json={"code": "1234", "confirm": "1234", "password": "Admin@2026!"}, headers=h).status_code == 400
    assert s.put("/api/door-code", json={"code": "4826", "confirm": "4826", "password": "faux"}, headers=h).status_code == 403
    c, ch = logged_in(app, USER, "User@2026!")
    assert c.put("/api/door-code", json={"code": "4826", "confirm": "4826", "password": "User@2026!"}, headers=ch).status_code == 403
    _set_code(app)
    assert "4826" not in (db(app).execute("SELECT valeur FROM parametres WHERE cle='code_porte_hash'").fetchone()[0])


# --------------------------------------------------------------------------- Rattachement de l'ESP32
def test_esp32_can_be_attached_to_approved_house(app):
    s, h = logged_in(app, ADMIN, "Admin@2026!")
    s.post("/api/admin/maisons", json={"libelle": "Villa test", "adresse": "1 rue Test", "titre_foncier": "RMAH-2027/10"},
           headers=h)
    conn = db(app)
    mid = conn.execute("SELECT MAX(maison_id) FROM maisons").fetchone()[0]
    # Maison non vérifiée (pas de propriétaire approuvé) → refus
    assert s.put(f"/api/admin/maisons/{mid}", json={"esp32": True}, headers=h).status_code == 409
    conn.execute("UPDATE maisons SET statut_verification='verifiee' WHERE maison_id=?", (mid,))
    conn.commit()
    assert s.put(f"/api/admin/maisons/{mid}", json={"esp32": True}, headers=h).status_code == 200
    assert s.get("/api/devices").get_json()["devices"] == []        # le super-admin n'est pas autorisé sur cette maison
    c, ch = logged_in(app, USER, "User@2026!")
    assert c.put("/api/admin/maisons/1", json={"esp32": True}, headers=ch).status_code == 403


def test_esp32_outage_sends_single_alert(app):
    hub = app.extensions["device_hub"]
    for k in hub.sim_links():
        hub.set_sim_link(k, False)
    conn = db(app)
    conn.execute("UPDATE devices SET last_seen='2020-01-01T00:00:00+00:00'")
    conn.commit()
    hub._check_connectivity()
    rows = conn.execute("SELECT description FROM notifications WHERE alert_type='deconnexion' AND canal='email'").fetchall()
    assert len(rows) == 1 and "ESP32 injoignable" in rows[0][0]
