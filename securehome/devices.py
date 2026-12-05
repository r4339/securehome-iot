"""
DeviceHub : couche d'abstraction entre la plateforme et les dispositifs IoT.

Flux d'une commande (identique en simulation et en réel) :

    Utilisateur ─► API Flask (auth + RBAC + CSRF + validation)
                 ─► DeviceHub.send_command()   : commande "pending", signée HMAC (ts + nonce)
                 ─► Transport.publish()         : MQTT (ESP32 réel) ou ESP32 virtuel (simulation)
    Dispositif   ─► vérifie la signature, exécute, renvoie un ACK signé
                 ─► DeviceHub.handle_device_message() : vérifie la signature,
                    met à jour l'état CONFIRMÉ et le heartbeat.

Règle d'or : l'état affiché et le statut "connecté" proviennent UNIQUEMENT
de messages confirmés par le dispositif (ACK / heartbeat signés).
"""
import json
import logging
import math
import random
import threading
import time
from datetime import datetime, timedelta, timezone

from .db import connect, log_event, now_iso
from .keypad import EntryControl
from .security import sign_payload, verify_payload

log = logging.getLogger("securehome.devices")

# Liste blanche des actions par dispositif (toute autre valeur est rejetée).
ACTIONS = {
    "led":    {"on", "off"},      # LED plafond du salon
    "led2":   {"on", "off"},      # LED plafond de la chambre
    "door":   {"open", "close"},
    "buzzer": {"on", "off", "arm", "disarm"},
}
ACTION_LABELS = {
    "on": "Allumer / Activer", "off": "Éteindre / Désactiver",
    "open": "Ouvrir", "close": "Fermer", "arm": "Armer l'alarme", "disarm": "Désarmer l'alarme",
}


def _parse(ts):
    return datetime.fromisoformat(ts) if ts else None


# ---------------------------------------------------------------------------
# Transports
# ---------------------------------------------------------------------------
class VirtualESP32:
    """
    ESP32 simulé, exécuté dans un thread. Il se comporte comme le vrai firmware :
    il VÉRIFIE la signature HMAC des commandes et renvoie des messages signés.
    Les données produites sont marquées "simulated": true.
    """

    def __init__(self, hub):
        self.hub = hub
        self.key = hub.hmac_key
        self.state = {
            "led": {"power": "off"},
            "led2": {"power": "off"},
            "lcd": {"line1": "", "line2": ""},
            "door": {"door": "closed"},
            "servo": {"angle": 0, "position": "closed"},
            "buzzer": {"alarm": "off", "armed": True},
            "pir": {"motion": False, "last_motion": None},
            "dht11": {"temperature": 22.5, "humidity": 48.0},
            "keypad": {"ready": True},
        }
        # Lien radio simulé par dispositif (l'admin peut le couper pour la démo).
        self.link = {k: True for k in self.state}
        self._t0 = time.time()
        # --- Monde virtuel : un visiteur (personnage 3D) sur l'allée de l'entrée.
        # distance = mètres entre le visiteur et la porte. Le PIR (monté à l'extérieur
        # au-dessus de la porte) « voit » uniquement ce qui entre dans sa zone.
        self.visitor = {"distance": self.VISITOR_START, "target": self.VISITOR_START}
        self._last_presence = 0.0
        self._lock = threading.Lock()
        threading.Thread(target=self._world_loop, daemon=True, name="virtual-world").start()

    # Paramètres du monde simulé (mètres, secondes)
    VISITOR_START = 7.5      # position de départ sur l'allée
    VISITOR_NEAR = 0.7       # arrêt devant la porte
    VISITOR_SPEED = 1.1      # vitesse de marche
    PIR_RANGE = 3.2          # portée utile du HC-SR501 dans l'axe de l'allée
    PIR_HOLD = 3.0           # temporisation du HC-SR501 après la dernière détection

    def set_visitor(self, action: str):
        with self._lock:
            self.visitor["target"] = self.VISITOR_NEAR if action == "approach" else self.VISITOR_START

    def world_state(self) -> dict:
        v = self.visitor
        return {"visitor": {"distance": round(v["distance"], 2), "target": v["target"],
                            "moving": abs(v["target"] - v["distance"]) > 0.01, "speed": self.VISITOR_SPEED},
                "pir_range": self.PIR_RANGE}

    def _send(self, payload: dict):
        self.hub.handle_device_message(sign_payload({**payload, "simulated": True}, self.key))

    def _world_loop(self):
        """Fait marcher le visiteur et applique la physique (simplifiée) du capteur PIR.
        C'est le CAPTEUR qui décide : il signale un mouvement dans sa zone, sans savoir
        qui est la personne (un PIR ne reconnaît ni n'identifie personne)."""
        dt = 0.2
        while True:
            time.sleep(dt)
            try:
                with self._lock:
                    v = self.visitor
                    step = self.VISITOR_SPEED * dt
                    if abs(v["target"] - v["distance"]) <= step:
                        moving = abs(v["target"] - v["distance"]) > 0
                        v["distance"] = v["target"]
                    else:
                        moving = True
                        v["distance"] += step if v["target"] > v["distance"] else -step
                    in_zone = v["distance"] <= self.PIR_RANGE
                if not self.link["pir"]:
                    continue
                now = time.time()
                # Le PIR détecte un CHANGEMENT infrarouge : une personne qui bouge dans la zone
                # (ou qui vient de s'y arrêter, pendant la temporisation).
                if in_zone and moving:
                    self._last_presence = now
                if in_zone and (moving or now - self._last_presence < self.PIR_HOLD):
                    if not self.state["pir"]["motion"]:
                        self.state["pir"] = {"motion": True, "last_motion": now_iso()}
                        self._send({"type": "telemetry", "device": "pir", **self.state["pir"]})
                        # Plus de sirène immédiate : le serveur ouvre un « délai d'entrée » pour saisir le code.
                elif self.state["pir"]["motion"] and now - self._last_presence >= self.PIR_HOLD:
                    self.state["pir"]["motion"] = False
                    self._send({"type": "telemetry", "device": "pir", **self.state["pir"]})
            except Exception:
                log.exception("Erreur dans le monde virtuel")

    def press_code(self, code: str) -> bool:
        """Saisie sur le clavier virtuel : envoyée signée, exactement comme le ferait le vrai clavier."""
        if not self.link["keypad"]:
            return False
        self._send({"type": "keypad", "device": "keypad", "code": code})
        return True

    def _lcd_lines(self) -> dict:
        """Texte affiché par l'écran LCD 16x2, calculé (comme sur le vrai ESP32)
        à partir des valeurs que le microcontrôleur connaît réellement."""
        dht, door, buz = self.state["dht11"], self.state["door"], self.state["buzzer"]
        if self.link["dht11"]:
            line1 = f"T:{dht['temperature']:.1f}C H:{dht['humidity']:.0f}%"
        else:
            line1 = "DHT11: ERREUR"
        if buz["alarm"] == "on":
            line2 = "!! ALARME !!"
        else:
            line2 = ("Porte:OUVERTE" if door["door"] == "open" else "Porte:FERMEE") + (" A" if buz["armed"] else "")
        return {"line1": line1[:16], "line2": line2[:16]}

    # Réception d'une commande (équivalent du callback MQTT sur l'ESP32)
    def publish(self, payload: dict):
        threading.Thread(target=self._execute, args=(payload,), daemon=True).start()

    def _execute(self, payload):
        time.sleep(random.uniform(0.3, 0.9))  # latence réseau réaliste
        device = payload.get("device")
        if not self.link.get(device, False):
            return  # dispositif injoignable : aucun ACK → timeout côté plateforme
        ok, reason = verify_payload(dict(payload), self.key, 3600)
        if not ok:
            log.warning("ESP32 virtuel : commande rejetée (%s)", reason)
            return
        action = payload["action"]
        if device in ("led", "led2"):
            self.state[device]["power"] = action
        elif device == "door":
            self.state["door"]["door"] = "open" if action == "open" else "closed"
            self.state["servo"] = {"angle": 90 if action == "open" else 0,
                                   "position": "open" if action == "open" else "closed"}
        elif device == "buzzer":
            if action in ("on", "off"):
                self.state["buzzer"]["alarm"] = action
            else:
                self.state["buzzer"]["armed"] = action == "arm"
                if action == "disarm":
                    self.state["buzzer"]["alarm"] = "off"
        ack = {"type": "ack", "device": device, "cmd_nonce": payload["nonce"], "ok": True,
               "state": self.state[device], "simulated": True}
        if device == "door":
            ack["linked"] = {"servo": self.state["servo"]}
        self.hub.handle_device_message(sign_payload(ack, self.key))

    # Boucle périodique : heartbeat + télémétrie
    def tick(self, n: int):
        online = [k for k, up in self.link.items() if up]
        if n % 2 == 0:
            self.hub.handle_device_message(sign_payload(
                {"type": "heartbeat", "devices": online, "states": {k: self.state[k] for k in online},
                 "simulated": True}, self.key))
        if self.link["dht11"]:
            t = time.time() - self._t0
            temp = 22.5 + 2.2 * math.sin(t / 90) + random.uniform(-0.3, 0.3)
            hum = 50 + 6 * math.cos(t / 120) + random.uniform(-1, 1)
            self.state["dht11"] = {"temperature": round(temp, 1), "humidity": round(hum, 1)}
            self.hub.handle_device_message(sign_payload(
                {"type": "telemetry", "device": "dht11", **self.state["dht11"], "simulated": True}, self.key))
        if self.link["lcd"]:
            self.hub.handle_device_message(sign_payload(
                {"type": "telemetry", "device": "lcd", **self._lcd_lines(), "simulated": True}, self.key))
        # PIR : plus de mouvements aléatoires. Les détections viennent uniquement du
        # visiteur virtuel (voir _world_loop). Ici, simple rappel périodique de l'état.
        if self.link["pir"] and n % 2 == 0:
            self._send({"type": "telemetry", "device": "pir", **self.state["pir"]})


class MqttTransport:
    """
    Transport réel via un broker MQTT (Mosquitto) — TLS + authentification.

    Topics :
        <base>/cmd/<device>        plateforme → ESP32   (commandes signées)
        <base>/ack/<device>        ESP32 → plateforme   (acquittements signés)
        <base>/telemetry/<device>  ESP32 → plateforme   (mesures signées)
        <base>/heartbeat           ESP32 → plateforme   (présence signée)
    """

    def __init__(self, hub, cfg):
        import paho.mqtt.client as mqtt  # import tardif : dépendance optionnelle

        self.hub = hub
        self.base = cfg["MQTT_BASE_TOPIC"]
        self.connected = False
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="securehome-platform")
        self.client.username_pw_set(cfg["MQTT_USERNAME"], cfg["MQTT_PASSWORD"])
        if cfg["MQTT_TLS"]:
            self.client.tls_set(ca_certs=cfg["MQTT_CA_CERT"] or None)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = lambda *a, **k: setattr(self, "connected", False)
        self.client.on_message = self._on_message
        self.client.connect_async(cfg["MQTT_HOST"], cfg["MQTT_PORT"], keepalive=30)
        self.client.loop_start()

    def _on_connect(self, client, _userdata, _flags, rc, _props=None):
        self.connected = rc == 0
        if self.connected:
            client.subscribe(f"{self.base}/ack/+", qos=1)
            client.subscribe(f"{self.base}/telemetry/+", qos=1)
            client.subscribe(f"{self.base}/heartbeat", qos=1)
            client.subscribe(f"{self.base}/state/+", qos=1)
            client.subscribe(f"{self.base}/keypad", qos=1)

    def _on_message(self, _client, _userdata, msg):
        try:
            self.hub.handle_device_message(json.loads(msg.payload.decode()))
        except (ValueError, UnicodeDecodeError):
            self.hub.security_event("Message MQTT mal formé rejeté", {"topic": msg.topic})

    def publish(self, payload: dict):
        self.client.publish(f"{self.base}/cmd/{payload['device']}", json.dumps(payload), qos=1)

    def tick(self, n):
        pass


# ---------------------------------------------------------------------------
# Hub
# ---------------------------------------------------------------------------
class DeviceHub:
    def __init__(self, app):
        cfg = app.config
        self.db_path = cfg["DATABASE"]
        self.hmac_key = cfg["DEVICE_HMAC_KEY"]
        self.max_skew = cfg["HMAC_MAX_SKEW"]
        self.online_timeout = cfg["DEVICE_ONLINE_TIMEOUT"]
        self.ack_timeout = cfg["COMMAND_ACK_TIMEOUT"]
        self.simulation = cfg["SIMULATION_MODE"]
        self.lock = threading.Lock()
        self.conn = connect(self.db_path)
        self.stats = {"published": 0, "received": 0, "rejected": 0, "last_message": None}
        self.notifier = app.extensions["notifier"]
        self._online = {}            # dernier état de connexion connu (détection des déconnexions)
        self.entry = EntryControl(self)  # clavier à code + délai d'entrée

        if cfg["MQTT_ENABLED"] and not self.simulation:
            self.transport = MqttTransport(self, cfg)
            self.transport_name = "MQTT/TLS"
        else:
            self.transport = VirtualESP32(self)
            self.transport_name = "Simulation (ESP32 virtuel)"
        self._stop = threading.Event()

    # -- cycle de vie ------------------------------------------------------
    def start(self):
        with self.lock:
            self.entry.persist()
            self.conn.commit()
        threading.Thread(target=self._loop, daemon=True, name="device-hub").start()

    # -- clavier à code / délai d'entrée -------------------------------------
    def schedule(self, delay, fn):
        t = threading.Timer(delay, fn)
        t.daemon = True
        t.start()

    def check_entry_deadline(self):
        with self.lock:
            actions = self.entry.check_deadline()
            self.conn.commit()
        self.run_actions(actions)

    def run_actions(self, actions):
        """Commandes décidées par le contrôle d'accès, envoyées SIGNÉES comme toute commande."""
        if not actions:
            return

        def worker():
            for a in actions:
                device, action = a[0], a[1]
                if len(a) > 2:                    # action différée (ex. refermeture de la porte)
                    time.sleep(a[2])
                    with self.lock:
                        row = self.conn.execute("SELECT state FROM devices WHERE key=?", (device,)).fetchone()
                    if device == "door" and row and json.loads(row["state"]).get("door") != "open":
                        continue
                self.send_command("clavier d'entrée (système)", device, action, "ESP32")
                time.sleep(0.4)
        threading.Thread(target=worker, daemon=True, name="entry-actions").start()

    def press_code(self, code: str) -> bool:
        return isinstance(self.transport, VirtualESP32) and self.transport.press_code(code)

    def _loop(self):
        n = 0
        while not self._stop.is_set():
            try:
                self.transport.tick(n)
                self._expire_commands()
                self._check_connectivity()
                if n % 60 == 0:
                    self._purge_old_readings()
            except Exception:  # la boucle ne doit jamais mourir
                log.exception("Erreur dans la boucle DeviceHub")
            n += 1
            self._stop.wait(5)

    # -- commandes ---------------------------------------------------------
    def send_command(self, username: str, device_key: str, action: str, ip: str) -> dict:
        payload = sign_payload({"type": "cmd", "device": device_key, "action": action, "by": username},
                               self.hmac_key)
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO commands (ts, username, device_key, action, nonce, status) VALUES (?,?,?,?,?,?)",
                (now_iso(), username, device_key, action, payload["nonce"], "pending"))
            cmd_id = cur.lastrowid
            log_event(self.conn, "command", f"{ACTION_LABELS.get(action, action)} → {device_key}",
                      "authorized", "normal", username=username, device_key=device_key, ip=ip,
                      details={"command_id": cmd_id, "signed": True})
        self.transport.publish(payload)
        self.stats["published"] += 1
        return {"id": cmd_id, "nonce": payload["nonce"], "status": "pending"}

    def command_status(self, conn, cmd_id: int):
        row = conn.execute("SELECT id, device_key, action, status, ts, acked_at FROM commands WHERE id=?",
                                (cmd_id,)).fetchone()
        return dict(row) if row else None

    def _expire_commands(self):
        limit = (datetime.now(timezone.utc) - timedelta(seconds=self.ack_timeout)).replace(microsecond=0).isoformat()
        with self.lock:
            rows = self.conn.execute("SELECT id, device_key, username FROM commands WHERE status='pending' AND ts < ?",
                                     (limit,)).fetchall()
            for r in rows:
                self.conn.execute("UPDATE commands SET status='timeout' WHERE id=?", (r["id"],))
                self.alert("anomalie_dispositif", f"Commande n°{r['id']} de {r['username']} non confirmée par le "
                                                  f"dispositif après {self.ack_timeout} s.", r["device_key"])
            self.conn.commit()

    # -- messages entrants -------------------------------------------------
    def alert(self, alert_type, description, device_key=None, gravite=None):
        """Alerte de sécurité (journal + WhatsApp selon les règles). À appeler sous self.lock."""
        self.notifier.raise_alert(self.conn, alert_type, description, device_key=device_key, gravite=gravite,
                                  simulated=self.simulation)

    def security_event(self, action, details=None, forged=False):
        with self.lock:
            self.stats["rejected"] += 1
            device = (details or {}).get("device") if isinstance(details, dict) else None
            device = device if isinstance(device, str) and device in self._keys() else None
            if forged:
                # Signature invalide / rejeu : quelqu'un tente d'injecter de faux messages
                self.alert("securite", f"{action}. Message ignoré (intégrité HMAC non vérifiée).", device)
            else:
                self.alert("anomalie_dispositif", action, device, gravite="faible")

    def _keys(self):
        return {r[0] for r in self.conn.execute("SELECT key FROM devices")}

    def _check_connectivity(self):
        """Détecte les DÉCONNEXIONS inattendues : passage « en ligne » → « hors ligne »."""
        with self.lock:
            rows = self.conn.execute("SELECT key, name, last_seen FROM devices").fetchall()
            lost = []
            for r in rows:
                online = self.is_online(r["last_seen"])
                prev = self._online.get(r["key"])
                self._online[r["key"]] = online
                if prev is True and not online:
                    lost.append(r)
                elif prev is False and online:
                    log_event(self.conn, "system", f"{r['name']} : liaison rétablie", "info", "normal",
                              device_key=r["key"])
            if len(lost) >= 2:
                # Plusieurs dispositifs perdus en même temps → c'est l'ESP32 (ou le réseau) :
                # UNE seule alerte au lieu d'une par dispositif (anti-spam).
                names = ", ".join(r["name"] for r in lost)
                self.alert("deconnexion", f"ESP32 injoignable : {len(lost)} dispositifs ne répondent plus "
                                          f"depuis {self.online_timeout} s ({names}).", lost[0]["key"])
            elif lost:
                self.alert("deconnexion", f"{lost[0]['name']} ne répond plus (aucun signal depuis "
                                          f"{self.online_timeout} s).", lost[0]["key"])

    def handle_device_message(self, msg: dict, verified: bool = False):
        """Point d'entrée UNIQUE des données provenant des dispositifs.

        `verified=True` uniquement quand l'appelant (endpoint d'ingestion HTTP)
        vient lui-même de vérifier la signature HMAC.
        """
        if not isinstance(msg, dict):
            return self.security_event("Message dispositif invalide")
        ok, reason = (True, "ok") if verified else verify_payload(dict(msg), self.hmac_key, self.max_skew)
        if not ok:
            return self.security_event(f"Message dispositif rejeté : {reason}",
                                       {"device": msg.get("device"), "type": msg.get("type")}, forged=True)
        self.stats["received"] += 1
        self.stats["last_message"] = now_iso()
        mtype = msg.get("type")
        ts = now_iso()
        actions = []
        with self.lock:
            if mtype == "heartbeat":
                for key in msg.get("devices", []):
                    self.conn.execute("UPDATE devices SET last_seen=? WHERE key=?", (ts, key))
                for key, state in (msg.get("states") or {}).items():
                    if key in ("led", "led2", "door", "servo", "buzzer"):
                        self.conn.execute("UPDATE devices SET state=? WHERE key=?", (json.dumps(state), key))
            elif mtype == "ack":
                device = msg.get("device")
                row = self.conn.execute("SELECT id, username FROM commands WHERE nonce=? AND status='pending'",
                                        (msg.get("cmd_nonce"),)).fetchone()
                if row is None:
                    self.stats["rejected"] += 1
                    self.alert("securite", "Acquittement reçu sans commande correspondante (rejeu ou injection ?).",
                               device if device in self._keys() else None, gravite="moyen")
                else:
                    status = "acked" if msg.get("ok") else "failed"
                    self.conn.execute("UPDATE commands SET status=?, acked_at=? WHERE id=?", (status, ts, row["id"]))
                    self.conn.execute("UPDATE devices SET state=?, last_seen=? WHERE key=?",
                                      (json.dumps(msg.get("state", {})), ts, device))
                    for lk, lstate in (msg.get("linked") or {}).items():
                        self.conn.execute("UPDATE devices SET state=?, last_seen=? WHERE key=?",
                                          (json.dumps(lstate), ts, lk))
                    log_event(self.conn, "command", "Exécution confirmée par le dispositif", "authorized",
                              "normal", username=row["username"], device_key=device,
                              details={"command_id": row["id"], "state": msg.get("state")})
                    if device == "buzzer" and msg.get("state", {}).get("alarm") == "on":
                        log_event(self.conn, "security", "Alarme sonore déclenchée", "info", "suspect",
                                  username=row["username"], device_key="buzzer")
            elif mtype == "state":
                # Changement d'état décidé localement par l'ESP32 (ex. sirène déclenchée par le PIR)
                device, state = msg.get("device"), msg.get("state")
                if device in ("led", "led2", "door", "servo", "buzzer") and isinstance(state, dict):
                    self.conn.execute("UPDATE devices SET state=?, last_seen=? WHERE key=?",
                                      (json.dumps(state), ts, device))
                    if device == "buzzer" and state.get("alarm") == "on":
                        log_event(self.conn, "security", "Sirène déclenchée localement par l'ESP32 (détection PIR)",
                                  "info", "suspect", device_key="buzzer")
            elif mtype == "telemetry":
                device = msg.get("device")
                if device == "dht11":
                    t, h = msg.get("temperature"), msg.get("humidity")
                    if not (isinstance(t, (int, float)) and isinstance(h, (int, float))
                            and -40 <= t <= 85 and 0 <= h <= 100):
                        self.stats["rejected"] += 1
                        self.alert("anomalie_dispositif", f"Mesure DHT11 hors plage rejetée (T={t}, H={h}) : capteur "
                                                          "défaillant ou données falsifiées.", "dht11")
                    else:
                        self.conn.execute(
                            "INSERT INTO sensor_readings (ts, temperature, humidity, simulated) VALUES (?,?,?,?)",
                            (ts, t, h, 1 if msg.get("simulated") else 0))
                        self.conn.execute("UPDATE devices SET state=?, last_seen=? WHERE key='dht11'",
                                          (json.dumps({"temperature": t, "humidity": h}), ts))
                        if t >= 35:
                            log_event(self.conn, "sensor", f"Température élevée : {t} °C", "info", "suspect",
                                      device_key="dht11")
                elif device == "lcd":
                    l1, l2 = msg.get("line1"), msg.get("line2")
                    if isinstance(l1, str) and isinstance(l2, str) and len(l1) <= 16 and len(l2) <= 16:
                        self.conn.execute("UPDATE devices SET state=?, last_seen=? WHERE key='lcd'",
                                          (json.dumps({"line1": l1, "line2": l2}), ts))
                    else:
                        self.stats["rejected"] += 1
                        self.alert("anomalie_dispositif", "Contenu LCD invalide rejeté (plus de 16 caractères).",
                                   "lcd", gravite="faible")
                elif device == "pir":
                    state = {"motion": bool(msg.get("motion")), "last_motion": msg.get("last_motion")}
                    prev = self.conn.execute("SELECT state FROM devices WHERE key='pir'").fetchone()
                    prev_state = json.loads(prev["state"]) if prev else {}
                    self.conn.execute("UPDATE devices SET state=?, last_seen=? WHERE key='pir'",
                                      (json.dumps(state), ts))
                    if state["motion"] and not prev_state.get("motion"):
                        origin = "PIR virtuel (simulation)" if msg.get("simulated") else "capteur PIR"
                        # Surveillance armée → délai d'entrée (code attendu) ; sinon simple information
                        actions += self.entry.on_motion(origin)
            elif mtype == "keypad":
                code = msg.get("code")
                origin = "clavier virtuel (simulation)" if msg.get("simulated") else "clavier physique"
                if isinstance(code, str) and code.isdigit() and 1 <= len(code) <= 12:
                    self.conn.execute("UPDATE devices SET last_seen=? WHERE key='keypad'", (ts,))
                    actions += self.entry.on_code(code, origin)
                else:
                    self.stats["rejected"] += 1
                    self.alert("anomalie_dispositif", "Saisie du clavier invalide rejetée.", "keypad", gravite="faible")
            self.conn.commit()
        self.run_actions(actions)

    # -- lecture -----------------------------------------------------------
    def is_online(self, last_seen) -> bool:
        ls = _parse(last_seen)
        return bool(ls) and (datetime.now(timezone.utc) - ls).total_seconds() <= self.online_timeout

    def snapshot(self, conn) -> list[dict]:
        """Lecture via la connexion de la requête HTTP (thread-safe)."""
        rows = conn.execute("SELECT * FROM devices ORDER BY rowid").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["state"] = json.loads(d["state"] or "{}")
            d["online"] = self.is_online(d["last_seen"])
            d["simulated"] = bool(d["simulated"])
            d["protected"] = bool(d["protected"])
            d["actions"] = sorted(ACTIONS.get(d["key"], []))
            pending = conn.execute(
                "SELECT id, action FROM commands WHERE device_key=? AND status='pending' ORDER BY id DESC LIMIT 1",
                (d["key"],)).fetchone()
            d["pending"] = dict(pending) if pending else None
            out.append(d)
        return out

    def transport_status(self) -> dict:
        connected = self.transport.connected if isinstance(self.transport, MqttTransport) else True
        return {"name": self.transport_name, "simulation": self.simulation, "connected": connected,
                "signed": True, "tls": not self.simulation, **self.stats}

    # -- outils de démonstration (simulation uniquement) -------------------
    def set_sim_link(self, device_key: str, up: bool) -> bool:
        if not isinstance(self.transport, VirtualESP32) or device_key not in self.transport.link:
            return False
        self.transport.link[device_key] = up
        return True

    def set_visitor(self, action: str) -> bool:
        if not isinstance(self.transport, VirtualESP32) or action not in ("approach", "leave"):
            return False
        self.transport.set_visitor(action)
        return True

    def world_state(self):
        return self.transport.world_state() if isinstance(self.transport, VirtualESP32) else None

    def sim_links(self) -> dict:
        return dict(self.transport.link) if isinstance(self.transport, VirtualESP32) else {}

    def inject_forged_message(self):
        """Démo : un attaquant envoie une commande non signée correctement → rejet."""
        forged = {"type": "ack", "device": "door", "cmd_nonce": "forged", "ok": True,
                  "state": {"door": "open"}, "ts": int(time.time()), "nonce": "x" + str(random.random()),
                  "sig": "0" * 64}
        self.handle_device_message(forged)

    def _purge_old_readings(self):
        limit = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        with self.lock:
            self.conn.execute("DELETE FROM sensor_readings WHERE ts < ?", (limit,))
            self.conn.commit()
