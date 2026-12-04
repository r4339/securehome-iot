"""
Tests : inscription, vérification de propriété, périmètre par maison,
alertes WhatsApp (anti-spam) et détection de présence simulée.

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
    assert login(app.test_client(), "alice@example.com", "Alice@Secure2026").status_code == 200   # pas de redirection
    link = re.search(r"(/verify/email/\S+)", outbox_last(app, "alice")).group(1)
    assert app.test_client().get(link).status_code == 200
    r = login(app.test_client(), "alice@example.com", "Alice@Secure2026")
    assert "en attente" in r.get_data(as_text=True)                                           # toujours en attente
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
    assert r.status_code == 200 and "attente" in r.get_data(as_text=True)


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
    assert c.get(link).status_code == 302                                   # → vérification du téléphone
    code = re.search(r"code de vérification est (\d{6})", outbox_last(app, "code de vérification")).group(1)
    tok = form_token(c, "/verify/phone")
    assert c.post("/verify/phone", data={"csrf_token": tok, "code": "000000" if code != "000000" else "111111"}
                  ).status_code == 200                                       # mauvais code refusé
    c.post("/verify/phone", data={"csrf_token": tok, "code": code})
    conn = db(app)
    req = conn.execute("SELECT demande_id, statut FROM demandes_admin ORDER BY demande_id DESC LIMIT 1").fetchone()
    assert req["statut"] == "a_examiner"
    assert login(app.test_client(), "bob@example.com", "Bob@Secure2026!").status_code == 200   # pas encore actif

    s, h = logged_in(app, ADMIN, "Admin@2026!")
    url = f"/api/admin/demandes/{req['demande_id']}/decision"
    r = s.post(url, json={"decision": "approve", "motif": "Contrôle cadastre OK"}, headers=h)
    assert r.status_code == 409                                              # justificatif non confirmé
    r = s.post(url, json={"decision": "approve", "motif": "Contrôle cadastre OK", "document_verifie": True}, headers=h)
    assert r.status_code == 200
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


# --------------------------------------------------------------------------- Alertes WhatsApp
def test_unauthenticated_command_triggers_whatsapp_alert_with_antispam(app):
    c = app.test_client()
    for _ in range(3):
        assert c.post("/api/devices/door/command", json={"action": "open"}).status_code == 401
    conn = db(app)
    rows = conn.execute("SELECT * FROM notifications WHERE alert_type='commande_non_authentifiee'").fetchall()
    assert len(rows) == 1                               # anti-spam : 3 tentatives → 1 message
    assert rows[0]["gravite"] == "moyen" and rows[0]["destinataire"].startswith("+212")
    for _ in range(15):                                 # le thread d'envoi traite la file (mode test)
        st = conn.execute("SELECT statut FROM notifications WHERE id=?", (rows[0]["id"],)).fetchone()[0]
        if st != "en_attente":
            break
        time.sleep(0.3)
    assert st == "mode_test"                            # jamais « envoyée » sans fournisseur réel
    text = conn.execute("SELECT corps FROM boite_dev WHERE canal='whatsapp' ORDER BY id DESC").fetchone()[0]
    for part in ("Type :", "Date :", "Dispositif :", "Description :", "Gravité : Moyen"):
        assert part in text


def test_unverified_admin_receives_no_whatsapp(app):
    conn = db(app)
    conn.execute("UPDATE administrateurs SET telephone_verified=0")
    conn.commit()
    app.test_client().post("/api/devices/led/command", json={"action": "on"})
    assert conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0


# --------------------------------------------------------------------------- Présence simulée
def test_visitor_triggers_pir_and_intrusion_alert(app):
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
    assert conn.execute("SELECT COUNT(*) FROM events WHERE action LIKE 'Intrusion potentielle%'").fetchone()[0] == 1
    assert '"alarm": "on"' in conn.execute("SELECT state FROM devices WHERE key='buzzer'").fetchone()[0]
