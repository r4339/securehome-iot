"""
API REST JSON de la plateforme.

Chaque route est protégée côté serveur :
  - @permission_required → session valide + permission RBAC (sinon 401/403 journalisé)
  - CSRF vérifié globalement pour POST/PUT/DELETE (voir security.verify_csrf)
  - Entrées validées (listes blanches, tailles, formats)
"""
import csv
import io
import json
from datetime import datetime, timedelta, timezone

from flask import Blueprint, Response, current_app, g, jsonify, request
from werkzeug.security import generate_password_hash

from .db import get_db, log_event, now_iso
from .devices import ACTIONS
from .security import (PERMISSIONS, ROLE_LABELS, clean_text, client_ip, has_permission,
                       password_policy_errors, permission_required, validate_username, verify_payload)

bp = Blueprint("api", __name__, url_prefix="/api")


def hub():
    return current_app.extensions["device_hub"]


def ok(**data):
    return jsonify({"ok": True, **data})


def fail(message, status=400):
    resp = jsonify({"ok": False, "error": message})
    resp.status_code = status
    return resp


def since(**delta) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# Session / profil
# ---------------------------------------------------------------------------
@bp.get("/me")
@permission_required("dashboard:view")
def me():
    u = g.user
    return ok(user={"username": u["username"], "full_name": u["full_name"], "role": u["role"],
                    "role_label": ROLE_LABELS[u["role"]],
                    "permissions": sorted(PERMISSIONS[u["role"]])})


# ---------------------------------------------------------------------------
# Tableau de bord
# ---------------------------------------------------------------------------
def security_posture(db, devices):
    """Calcule un score de sécurité global (0-100) et ses facteurs."""
    factors = []
    score = 100
    denied = db.execute("SELECT COUNT(*) FROM events WHERE severity='denied' AND acknowledged=0 AND ts>=?",
                        (since(hours=24),)).fetchone()[0]
    suspect = db.execute("SELECT COUNT(*) FROM events WHERE severity='suspect' AND acknowledged=0 AND ts>=?",
                         (since(hours=24),)).fetchone()[0]
    locked = db.execute("SELECT COUNT(*) FROM users WHERE locked_until > ?", (now_iso(),)).fetchone()[0]
    offline = sum(1 for d in devices if not d["online"])
    if denied:
        score -= min(25, denied * 3)
        factors.append(f"{denied} accès refusé(s) non traité(s)")
    if suspect:
        score -= min(30, suspect * 5)
        factors.append(f"{suspect} événement(s) suspect(s)")
    if locked:
        score -= 10
        factors.append(f"{locked} compte(s) verrouillé(s)")
    if offline:
        score -= min(20, offline * 5)
        factors.append(f"{offline} dispositif(s) hors ligne")
    if current_app.config["DEVICE_HMAC_KEY"].startswith("change-me"):
        score -= 5
        factors.append("Clé HMAC par défaut (à changer en production)")
    score = max(0, score)
    level = "secure" if score >= 80 else "warning" if score >= 50 else "critical"
    label = {"secure": "Sécurisé", "warning": "Vigilance", "critical": "Critique"}[level]
    return {"score": score, "level": level, "label": label, "factors": factors,
            "alerts": denied + suspect}


@bp.get("/dashboard")
@permission_required("dashboard:view")
def dashboard():
    db = get_db()
    devices = hub().snapshot(db)
    dht = next((d for d in devices if d["key"] == "dht11"), None)
    last = db.execute("SELECT ts, username, device_key, action, result, severity FROM events "
                      "ORDER BY id DESC LIMIT 1").fetchone()
    recent = db.execute("SELECT ts, username, device_key, category, action, result, severity FROM events "
                        "ORDER BY id DESC LIMIT 6").fetchall()
    return ok(
        devices_total=len(devices),
        devices_online=sum(1 for d in devices if d["online"]),
        security=security_posture(db, devices),
        sensor={"temperature": dht["state"].get("temperature") if dht and dht["online"] else None,
                "humidity": dht["state"].get("humidity") if dht and dht["online"] else None,
                "online": bool(dht and dht["online"]), "last_seen": dht["last_seen"] if dht else None},
        last_activity=dict(last) if last else None,
        recent=[dict(r) for r in recent],
        devices=[{"key": d["key"], "name": d["name"], "online": d["online"], "state": d["state"]}
                 for d in devices],
        simulation=hub().simulation,
    )


@bp.get("/readings")
@permission_required("dashboard:view")
def readings():
    window = request.args.get("range", "1h")
    delta = {"15m": {"minutes": 15}, "1h": {"hours": 1}, "6h": {"hours": 6}, "24h": {"hours": 24}}.get(window)
    if delta is None:
        return fail("Plage invalide.")
    rows = get_db().execute("SELECT ts, temperature, humidity FROM sensor_readings WHERE ts>=? ORDER BY ts",
                            (since(**delta),)).fetchall()
    # Sous-échantillonnage pour garder des graphiques fluides (≤ 180 points)
    step = max(1, len(rows) // 180)
    pts = [dict(r) for r in rows[::step]]
    return ok(points=pts, simulated=hub().simulation)


# ---------------------------------------------------------------------------
# Dispositifs
# ---------------------------------------------------------------------------
@bp.get("/devices")
@permission_required("devices:view")
def devices():
    role = g.user["role"]
    items = hub().snapshot(get_db())
    for d in items:
        d["can_control"] = bool(d["actions"]) and has_permission(role, f"devices:control:{d['key']}")
    return ok(devices=items, transport=hub().transport_status())


@bp.post("/devices/<key>/command")
@permission_required("devices:view")
def device_command(key):
    db = get_db()
    user = g.user["username"]
    # 1) Dispositif connu et pilotable ?
    if key not in ACTIONS:
        log_event(db, "command", f"Commande vers dispositif inconnu/non pilotable '{clean_text(key, 20)}'",
                  "denied", "suspect", username=user, ip=client_ip())
        return fail("Dispositif inconnu ou non pilotable.", 404)
    # 2) RBAC : permission spécifique au dispositif
    if not has_permission(g.user["role"], f"devices:control:{key}"):
        log_event(db, "command", f"Commande refusée (droits insuffisants) → {key}", "denied", "denied",
                  username=user, device_key=key, ip=client_ip())
        return fail("Votre rôle ne permet pas de piloter ce dispositif.", 403)
    # 3) Validation de l'action (liste blanche)
    body = request.get_json(silent=True) or {}
    action = body.get("action")
    if not isinstance(action, str) or action not in ACTIONS[key]:
        log_event(db, "command", "Action invalide rejetée", "denied", "suspect", username=user,
                  device_key=key, ip=client_ip(), details={"action": str(action)[:30]})
        return fail("Action non autorisée pour ce dispositif.")
    # 4) Le dispositif doit être confirmé en ligne
    dev = next((d for d in hub().snapshot(db) if d["key"] == key), None)
    if not dev or not dev["online"]:
        log_event(db, "command", "Commande non envoyée : dispositif hors ligne", "denied", "normal",
                  username=user, device_key=key, ip=client_ip())
        return fail("Dispositif non connecté : la commande n'a pas été envoyée.", 409)
    if dev["pending"]:
        return fail("Une commande est déjà en attente de confirmation sur ce dispositif.", 409)
    cmd = hub().send_command(user, key, action, client_ip())
    return ok(command=cmd)


@bp.get("/commands/<int:cmd_id>")
@permission_required("devices:view")
def command_status(cmd_id):
    st = hub().command_status(get_db(), cmd_id)
    return ok(command=st) if st else fail("Commande introuvable.", 404)


@bp.post("/devices/ingest")
def device_ingest():
    """
    Ingestion HTTP pour Node-RED / ESP32 (alternative à MQTT).
    Authentifiée par signature HMAC (pas de session) — tout message non signé est rejeté.
    """
    msg = request.get_json(silent=True)
    if not isinstance(msg, dict):
        return fail("JSON attendu.")
    valid, reason = verify_payload(dict(msg), current_app.config["DEVICE_HMAC_KEY"],
                                   current_app.config["HMAC_MAX_SKEW"])
    if not valid:
        log_event(get_db(), "security", f"Ingestion rejetée : {reason}", "denied", "suspect", ip=client_ip())
        return fail("Signature invalide.", 401)
    # Signature déjà vérifiée (et nonce consommé) : on transmet au point d'entrée unique du hub.
    hub().handle_device_message(msg, verified=True)
    return ok()


# ---------------------------------------------------------------------------
# Centre de sécurité
# ---------------------------------------------------------------------------
@bp.get("/security")
@permission_required("security:view")
def security_center():
    db = get_db()
    devices = hub().snapshot(db)
    day = since(hours=24)
    att = db.execute("SELECT SUM(success), SUM(1-success), COUNT(DISTINCT ip) FROM login_attempts WHERE ts>=?",
                     (day,)).fetchone()
    attempts = db.execute("SELECT ts, username, ip, success, reason FROM login_attempts ORDER BY id DESC LIMIT 12"
                          ).fetchall()
    alerts = db.execute("SELECT id, ts, username, device_key, category, action, result, severity, ip, details "
                        "FROM events WHERE severity IN ('suspect','denied') AND acknowledged=0 "
                        "ORDER BY id DESC LIMIT 30").fetchall()
    cmds = db.execute("SELECT id, ts, username, device_key, action, status, acked_at FROM commands "
                      "ORDER BY id DESC LIMIT 12").fetchall()
    cmd_stats = db.execute("SELECT status, COUNT(*) c FROM commands WHERE ts>=? GROUP BY status", (day,)).fetchall()
    by_sev = db.execute("SELECT severity, COUNT(*) c FROM events WHERE ts>=? GROUP BY severity", (day,)).fetchall()
    # Histogramme horaire des accès autorisés / refusés sur 12 h
    hourly = db.execute(
        "SELECT substr(ts,1,13) h, SUM(result='authorized') a, SUM(result='denied') d FROM events "
        "WHERE ts>=? GROUP BY h ORDER BY h", (since(hours=12),)).fetchall()
    sessions = db.execute("SELECT username, role, last_login, locked_until, failed_attempts FROM users ORDER BY username"
                          ).fetchall()
    return ok(
        posture=security_posture(db, devices),
        auth={"method": "Session serveur + mot de passe haché (scrypt)", "rbac": True, "csrf": True,
              "idle_timeout_min": current_app.config["SESSION_IDLE_TIMEOUT"] // 60,
              "lockout": f"{current_app.config['MAX_FAILED_LOGINS']} échecs → {current_app.config['LOCKOUT_MINUTES']} min",
              "accounts": [dict(s) | {"locked": bool(s["locked_until"] and s["locked_until"] > now_iso())}
                           for s in sessions]},
        attempts_stats={"success": att[0] or 0, "failed": att[1] or 0, "ips": att[2] or 0},
        attempts=[dict(a) for a in attempts],
        alerts=[dict(a) for a in alerts],
        commands=[dict(c) for c in cmds],
        command_stats={r["status"]: r["c"] for r in cmd_stats},
        severity_stats={r["severity"]: r["c"] for r in by_sev},
        hourly=[dict(h) for h in hourly],
        mqtt=hub().transport_status(),
        protection=[{"key": d["key"], "name": d["name"], "online": d["online"], "signed": d["protected"],
                     "acl": "admin" if d["key"] in ("door", "buzzer") else ("admin + user" if d["key"] in ("led", "led2") else "lecture"),
                     "simulated": d["simulated"]} for d in devices],
        sim_links=hub().sim_links(),
    )


@bp.post("/alerts/<int:event_id>/ack")
@permission_required("security:view")
def ack_alert(event_id):
    db = get_db()
    db.execute("UPDATE events SET acknowledged=1 WHERE id=?", (event_id,))
    db.commit()
    return ok()


@bp.post("/alerts/ack-all")
@permission_required("security:view")
def ack_all():
    db = get_db()
    n = db.execute("UPDATE events SET acknowledged=1 WHERE acknowledged=0 AND severity IN ('suspect','denied')").rowcount
    log_event(db, "admin", f"{n} alerte(s) marquée(s) comme traitée(s)", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok(count=n)


@bp.get("/notifications")
@permission_required("dashboard:view")
def notifications():
    """Événements récents pour les toasts temps réel (filtrés selon le rôle)."""
    after = request.args.get("after", 0, type=int)
    db = get_db()
    if g.user["role"] == "admin":
        rows = db.execute("SELECT id, ts, username, device_key, category, action, result, severity FROM events "
                          "WHERE id>? AND (severity!='normal' OR category='command') ORDER BY id DESC LIMIT 15",
                          (after,)).fetchall()
    else:
        rows = db.execute("SELECT id, ts, username, device_key, category, action, result, severity FROM events "
                          "WHERE id>? AND (username=? OR category='sensor') AND (severity!='normal' OR category='command') "
                          "ORDER BY id DESC LIMIT 15", (after, g.user["username"])).fetchall()
    last_id = db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
    return ok(items=[dict(r) for r in rows], last_id=last_id)


# ---------------------------------------------------------------------------
# Simulation (admin, démonstration devant le jury)
# ---------------------------------------------------------------------------
@bp.post("/simulation/link")
@permission_required("users:manage")
def sim_link():
    body = request.get_json(silent=True) or {}
    key, up = body.get("device"), body.get("online")
    if not isinstance(up, bool) or not hub().set_sim_link(str(key), up):
        return fail("Paramètres invalides ou simulation inactive.")
    log_event(get_db(), "system", f"[SIMULATION] Liaison {'rétablie' if up else 'coupée'}", "info", "normal",
              username=g.user["username"], device_key=key, ip=client_ip())
    return ok(links=hub().sim_links())


@bp.post("/simulation/forge")
@permission_required("users:manage")
def sim_forge():
    """Démontre le rejet d'un message falsifié (signature HMAC invalide)."""
    if not hub().simulation:
        return fail("Disponible uniquement en mode simulation.")
    hub().inject_forged_message()
    return ok()


# ---------------------------------------------------------------------------
# Journalisation
# ---------------------------------------------------------------------------
def _log_query(args):
    where, params = [], []
    if g.user["role"] != "admin":           # un utilisateur standard ne voit que ses actions
        where.append("username=?")
        params.append(g.user["username"])
    elif args.get("user"):
        where.append("username=?")
        params.append(clean_text(args.get("user"), 32))
    if args.get("device"):
        where.append("device_key=?")
        params.append(clean_text(args.get("device"), 20))
    if args.get("category") in ("auth", "command", "security", "sensor", "system", "admin"):
        where.append("category=?")
        params.append(args["category"])
    if args.get("result") in ("authorized", "denied", "info"):
        where.append("result=?")
        params.append(args["result"])
    if args.get("severity") in ("normal", "suspect", "denied"):
        where.append("severity=?")
        params.append(args["severity"])
    for field, op, suffix in (("from", ">=", "T00:00:00"), ("to", "<=", "T23:59:59")):
        val = args.get(field, "")
        try:
            datetime.strptime(val, "%Y-%m-%d")
            where.append(f"ts {op} ?")
            params.append(val + suffix)
        except ValueError:
            pass
    if args.get("q"):
        where.append("(action LIKE ? OR details LIKE ?)")
        q = f"%{clean_text(args.get('q'), 60)}%"
        params += [q, q]
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return clause, params


@bp.get("/logs")
@permission_required("logs:view")
def logs():
    db = get_db()
    clause, params = _log_query(request.args)
    page = max(1, request.args.get("page", 1, type=int))
    size = min(100, max(10, request.args.get("size", 25, type=int)))
    total = db.execute(f"SELECT COUNT(*) FROM events{clause}", params).fetchone()[0]
    rows = db.execute(f"SELECT id, ts, username, device_key, category, action, result, severity, ip, details "
                      f"FROM events{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                      params + [size, (page - 1) * size]).fetchall()
    users = [r[0] for r in db.execute("SELECT DISTINCT username FROM events WHERE username IS NOT NULL ORDER BY 1")]
    return ok(items=[dict(r) for r in rows], total=total, page=page, size=size,
              users=users if g.user["role"] == "admin" else [g.user["username"]])


@bp.get("/logs/export.csv")
@permission_required("logs:view")
def logs_export():
    clause, params = _log_query(request.args)
    rows = get_db().execute(f"SELECT ts, username, device_key, category, action, result, severity, ip "
                            f"FROM events{clause} ORDER BY id DESC LIMIT 5000", params).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Date (UTC)", "Utilisateur", "Dispositif", "Catégorie", "Action", "Résultat", "Niveau", "IP"])
    for r in rows:
        # Neutralise l'injection de formules dans les tableurs
        w.writerow([("'" + str(v)) if str(v or "").startswith(("=", "+", "-", "@")) else (v or "") for v in r])
    log_event(get_db(), "admin", "Export CSV du journal", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=journal_securehome.csv"})


# ---------------------------------------------------------------------------
# Gestion des utilisateurs (administrateur uniquement)
# ---------------------------------------------------------------------------
def _user_row(r):
    return {"id": r["id"], "username": r["username"], "full_name": r["full_name"], "role": r["role"],
            "role_label": ROLE_LABELS[r["role"]], "active": bool(r["active"]), "last_login": r["last_login"],
            "created_at": r["created_at"], "locked": bool(r["locked_until"] and r["locked_until"] > now_iso())}


@bp.get("/users")
@permission_required("users:manage")
def users_list():
    rows = get_db().execute("SELECT * FROM users ORDER BY role, username").fetchall()
    return ok(users=[_user_row(r) for r in rows],
              permissions={role: sorted(p) for role, p in PERMISSIONS.items()})


@bp.post("/users")
@permission_required("users:manage")
def users_create():
    db = get_db()
    body = request.get_json(silent=True) or {}
    username = str(body.get("username", "")).strip()
    full_name = clean_text(body.get("full_name"), 60)
    role = body.get("role")
    password = str(body.get("password", ""))
    if not validate_username(username):
        return fail("Identifiant invalide (3-32 caractères : lettres, chiffres, . _ -).")
    if role not in PERMISSIONS:
        return fail("Rôle invalide.")
    if not full_name:
        return fail("Le nom complet est obligatoire.")
    errs = password_policy_errors(password)
    if errs:
        return fail("Mot de passe trop faible : " + ", ".join(errs) + ".")
    if db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        return fail("Cet identifiant existe déjà.", 409)
    db.execute("INSERT INTO users (username, full_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
               (username, full_name, generate_password_hash(password), role, now_iso()))
    log_event(db, "admin", f"Création du compte '{username}' ({ROLE_LABELS[role]})", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok()


@bp.put("/users/<int:uid>")
@permission_required("users:manage")
def users_update(uid):
    db = get_db()
    target = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not target:
        return fail("Utilisateur introuvable.", 404)
    body = request.get_json(silent=True) or {}
    is_self = target["id"] == g.user["id"]
    changes = []
    if "full_name" in body:
        name = clean_text(body["full_name"], 60)
        if not name:
            return fail("Le nom complet est obligatoire.")
        db.execute("UPDATE users SET full_name=? WHERE id=?", (name, uid))
        changes.append("nom")
    if "role" in body:
        if body["role"] not in PERMISSIONS:
            return fail("Rôle invalide.")
        if is_self and body["role"] != "admin":
            return fail("Vous ne pouvez pas retirer votre propre rôle administrateur.")
        db.execute("UPDATE users SET role=? WHERE id=?", (body["role"], uid))
        changes.append(f"rôle={body['role']}")
    if "active" in body:
        if not isinstance(body["active"], bool):
            return fail("Valeur invalide.")
        if is_self and not body["active"]:
            return fail("Vous ne pouvez pas désactiver votre propre compte.")
        db.execute("UPDATE users SET active=? WHERE id=?", (1 if body["active"] else 0, uid))
        changes.append("activé" if body["active"] else "désactivé")
    if body.get("password"):
        errs = password_policy_errors(str(body["password"]))
        if errs:
            return fail("Mot de passe trop faible : " + ", ".join(errs) + ".")
        db.execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(str(body["password"])), uid))
        changes.append("mot de passe réinitialisé")
    if body.get("unlock"):
        db.execute("UPDATE users SET locked_until=NULL, failed_attempts=0 WHERE id=?", (uid,))
        changes.append("déverrouillé")
    # Garde-fou : il doit toujours rester au moins un administrateur actif.
    if db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0] == 0:
        db.rollback()
        return fail("Il doit rester au moins un administrateur actif.")
    db.commit()
    log_event(db, "admin", f"Modification du compte '{target['username']}' : {', '.join(changes) or 'aucune'}",
              "authorized", "normal", username=g.user["username"], ip=client_ip())
    return ok()


@bp.delete("/users/<int:uid>")
@permission_required("users:manage")
def users_delete(uid):
    db = get_db()
    target = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not target:
        return fail("Utilisateur introuvable.", 404)
    if target["id"] == g.user["id"]:
        return fail("Vous ne pouvez pas supprimer votre propre compte.")
    if target["role"] == "admin" and db.execute(
            "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0] <= 1:
        return fail("Impossible de supprimer le dernier administrateur.")
    db.execute("DELETE FROM users WHERE id=?", (uid,))
    log_event(db, "admin", f"Suppression du compte '{target['username']}'", "authorized", "normal",
              username=g.user["username"], ip=client_ip())
    return ok()
