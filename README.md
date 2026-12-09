# SecureHome IoT — Sécurisation des dispositifs IoT dans un réseau domestique intelligent

Plateforme web de supervision et de contrôle d'une maison intelligente (ESP32), centrée sur la cybersécurité :
authentification forte, RBAC appliqué côté serveur, commandes signées HMAC, journalisation complète.

> **Mode simulation** : tant que l'ESP32 n'est pas branché, un *ESP32 virtuel* produit les données.
> Elles sont signalées partout (badge « DONNÉES SIMULÉES », étiquette « SIMULÉ » sur chaque dispositif).
> L'ESP32 virtuel suit exactement le même protocole que le vrai firmware (signature, ACK, heartbeat).

---

## 1. Démarrage rapide

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows   (Linux/macOS : source .venv/bin/activate)
pip install -r requirements.txt
python run.py
```

Ouvrir **https://127.0.0.1:5000**

| Compte (e-mail) | Mot de passe (démo) | Rôle |
|---|---|---|
| `admin@securehome.local` | `Admin@2026!` | Super-administrateur (vérificateur habilité), propriétaire de la maison de démo |
| `user@securehome.local`  | `User@2026!`  | Utilisateur standard : consultation, éclairage, ses propres informations |

Les comptes sont créés au premier lancement (base `instance/smarthome.db`) : c'est la **création initiale
contrôlée** du premier super-administrateur, définie côté serveur et jamais via un formulaire public.
Changez ces valeurs dans `.env` (copie de `.env.example`, chargé automatiquement et jamais publié).

> Une base créée avec une version précédente est migrée automatiquement : les anciens comptes `admin` / `user`
> deviennent `admin@securehome.local` / `user@securehome.local` (mots de passe inchangés).

### Tests automatisés

```bash
python -m pytest -v
```

34 tests vérifient les exigences de sécurité : refus des commandes non authentifiées (401),
RBAC côté serveur (403), CSRF, validation des actions, verrouillage anti-force brute,
hachage des mots de passe, en-têtes HTTP, signature HMAC et anti-rejeu, cycle commande → ACK,
inscriptions (aucun rôle admin auto-attribuable), vérification de propriété, périmètre par maison,
alertes e-mail avec anti-spam et détection de présence simulée.

Guides détaillés : [docs/GUIDE_MAISON_3D.md](docs/GUIDE_MAISON_3D.md) ·
[docs/GUIDE_COMPTES_ALERTES.md](docs/GUIDE_COMPTES_ALERTES.md).

---

## 2. Architecture

```
┌──────────────┐  HTTPS (session + CSRF)  ┌──────────────────────────────┐
│ Navigateur   │ ───────────────────────► │ Flask                        │
│ HTML/CSS/JS  │ ◄─────── JSON ────────── │  auth.py   connexion, verrou │
│ Bootstrap 5  │                          │  security.py RBAC, CSRF, HMAC│
│ Chart.js     │                          │  api.py    API REST protégée │
└──────────────┘                          │  devices.py DeviceHub        │
                                          │  db.py     SQLite            │
                                          └──────┬───────────────────────┘
                                                 │ commandes signées HMAC
                         ┌───────────────────────┼──────────────────────┐
                         │ SIMULATION_MODE=true  │ MQTT_ENABLED=true    │
                         ▼                       ▼                      │
                 ESP32 virtuel (thread)   Mosquitto (TLS 8883, ACL) ◄───┤
                                                 │                      │
                                          ┌──────┴──────┐        ┌──────┴──────┐
                                          │   ESP32     │        │  Node-RED   │
                                          │ LED, DHT11, │        │ pont HTTP / │
                                          │ PIR, buzzer │        │ automatismes│
                                          │ servo/porte │        └─────────────┘
                                          └─────────────┘
```

Arborescence :

```
run.py                 point d'entrée
config.py              configuration (variables d'environnement)
securehome/
  __init__.py          fabrique Flask, chaîne de sécurité, pages d'erreur
  auth.py              connexion / déconnexion / anti-force brute
  security.py          RBAC, CSRF, validation, HMAC, en-têtes HTTP
  api.py               API REST JSON
  devices.py           DeviceHub, ESP32 virtuel, transport MQTT
  views.py             pages HTML
  db.py                schéma SQLite, journal d'audit
templates/             Jinja2 (login, dashboard, devices, house, security, users, logs)
static/css/app.css     design system (thème sombre)
static/js/             un module JS par page (aucun script inline → CSP stricte)
static/js/house3d/     maison 3D Three.js (module indépendant + page)
docs/                  guide pas à pas de la maison 3D
iot/esp32/             firmware Arduino ESP32
iot/node-red/          flow Node-RED importable
iot/mosquitto/         configuration broker TLS + ACL
```

---

## 3. Mesures de cybersécurité

| Menace | Contre-mesure | Où |
|---|---|---|
| Vol de base de données | Mots de passe hachés **scrypt** + sel (Werkzeug) | `db.py`, `api.py` |
| Force brute | Verrouillage après 5 échecs (5 min), message d'erreur générique, temps constant | `auth.py` |
| Énumération de comptes | Même message et même coût de hachage si l'utilisateur n'existe pas | `auth.py` |
| Vol / fixation de session | Cookie `HttpOnly`, `SameSite=Strict`, `Secure` en HTTPS, session régénérée à la connexion, expiration après 15 min d'inactivité | `config.py`, `security.py` |
| Élévation de privilèges | **RBAC vérifié côté serveur** sur chaque route (pages ET API) ; compte désactivé ou rôle modifié → session invalidée immédiatement | `security.py` |
| CSRF | Jeton par session exigé sur tout POST/PUT/DELETE | `security.py` |
| XSS | Échappement Jinja + `esc()` côté JS, **Content-Security-Policy** sans script inline | `security.py`, `app.js` |
| Injection SQL | Requêtes 100 % paramétrées | partout |
| Clickjacking / sniffing | `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy` | `security.py` |
| Commande non autorisée | Session + permission par dispositif + **liste blanche d'actions** + dispositif confirmé en ligne | `api.py` |
| Falsification / rejeu de commande | **HMAC-SHA256** + nonce unique + horodatage (±60 s), vérifiés par l'ESP32 | `security.py`, `.ino` |
| Faux capteur / faux ACK | Télémétrie et ACK signés, ACK accepté seulement s'il correspond à une commande en attente, valeurs hors plage rejetées | `devices.py` |
| Écoute réseau | MQTT sur **TLS** (8883), pas de port en clair | `mosquitto.conf` |
| Accès broker | Pas d'anonyme, comptes séparés, **ACL** de moindre privilège | `iot/mosquitto/acl` |
| Injection CSV | Cellules commençant par `= + - @` neutralisées à l'export | `api.py` |
| Traçabilité | Toute action (autorisée ou refusée) journalisée avec utilisateur, IP, dispositif | `events` |

**Règle d'affichage** : un dispositif n'est « Connecté » que si un heartbeat ou un ACK **signé** a été reçu
depuis moins de 30 s. L'état affiché n'est modifié **qu'après l'acquittement** du dispositif ; sans ACK,
la commande passe en « Non confirmée » et l'interface conserve l'ancien état.

---

## 4. Maison 3D

La page **Maison 3D** affiche un jumeau numérique de la maison (Three.js) : entrée, salon, cuisine,
chambre, toit amovible et vue en coupe. Les 9 dispositifs (ESP32, PIR, DHT11, 2 LED, servo, porte,
buzzer, LCD 16×2) sont placés à leur emplacement réel, cliquables, et animés selon leur **état confirmé**.
Elle intègre une démonstration où une commande sans authentification est refusée (401).

Guide détaillé pour débutant : [docs/GUIDE_MAISON_3D.md](docs/GUIDE_MAISON_3D.md).

---

## 5. Comptes, vérification de propriété et alertes e-mail

- **Deux tables distinctes** : `administrateurs` et `utilisateurs`. Le rôle est déduit de la table, jamais d'un champ de formulaire.
- **Utilisateur** : `/register` → vérification e-mail → validation par un administrateur qui lui attribue une maison.
- **Administrateur** : `/register/admin` (titre foncier + justificatif) → e-mail vérifié →
  examen du justificatif et appel de confirmation du téléphone par un super-administrateur → approbation → autorisation sur la maison.
- **Maisons** : registre (`maisons`), propriétaires vérifiés (`proprietaires`), autorisations (`autorisations_maison`),
  demandes (`demandes_admin`). Chaque administrateur ne voit que ses maisons.
- **Données sensibles** : titre foncier chiffré (Fernet) + empreinte HMAC pour la recherche, justificatifs chiffrés sur disque,
  consultation réservée aux vérificateurs et journalisée.
- **Alertes e-mail (Gmail)** : intrusion, connexion non autorisée, commande sans authentification, anomalie, déconnexion,
  événement de sécurité, échecs multiples → aux administrateurs **vérifiés** de la maison concernée.
  Filtrage par gravité, délai anti-spam par type, plafond horaire, historique avec statut.
  Sans SMTP configuré : **mode test** (rien n'est envoyé, statut « Mode test »). Le canal WhatsApp a été retiré.

Détails, configuration et procédure de test : [docs/GUIDE_COMPTES_ALERTES.md](docs/GUIDE_COMPTES_ALERTES.md).

---

## 6. Scénarios de démonstration (soutenance)

1. **Connexion** : 5 mauvais mots de passe sur `user@securehome.local` → compte verrouillé, alerte critique « échecs multiples » (dashboard + e-mail).
2. **RBAC** : connecté en `user@securehome.local`, les commandes Porte/Buzzer sont verrouillées. Pour prouver que le serveur refuse
   réellement, ouvrir la console du navigateur (F12) et lancer :
   ```js
   SH.api("/api/devices/door/command", {method: "POST", body: {action: "open"}})
   ```
   → **403**, et l'événement « Commande refusée (droits insuffisants) » apparaît dans le journal.
   De même, `/security` et `/users` renvoient une page 403 journalisée.
3. **Non authentifié** : `curl -X POST http://127.0.0.1:5000/api/devices/led/command` → 401 / 400 (CSRF), aucune commande émise.
4. **Commande confirmée** : en `admin@securehome.local`, ouvrir la porte → « en attente de confirmation » → ACK signé → servo à 90°.
5. **Perte de liaison** : Centre de sécurité › Laboratoire › couper la liaison « Porte » → après 30 s elle passe
   « Hors ligne », ses commandes sont refusées (409) et le score de sécurité baisse.
6. **Message falsifié** : bouton « Injecter un message falsifié » → rejet (signature invalide) visible dans les alertes.

---

## 7. Passage au matériel réel

1. **Broker** : installer Mosquitto, générer une CA + certificat serveur (OpenSSL), copier
   `iot/mosquitto/mosquitto.conf` et `acl`, créer les comptes `platform`, `esp32`, `nodered` avec `mosquitto_passwd`.
2. **ESP32** : copier `secrets.example.h` en `secrets.h`, renseigner Wi-Fi, broker, `HMAC_KEY`, certificat CA ;
   téléverser `securehome_esp32.ino` (bibliothèques : PubSubClient, ArduinoJson 7, DHT sensor library, ESP32Servo).
3. **Plateforme** : définir les variables d'environnement puis relancer :
   ```
   SIMULATION_MODE=false
   MQTT_ENABLED=true
   MQTT_HOST=192.168.1.10   MQTT_PORT=8883   MQTT_USERNAME=platform   MQTT_PASSWORD=...
   MQTT_CA_CERT=chemin/vers/ca.crt
   DEVICE_HMAC_KEY=<même clé que l'ESP32, 32+ caractères aléatoires>
   SECRET_KEY=<clé aléatoire longue>
   SESSION_COOKIE_SECURE=true   (derrière un reverse proxy HTTPS)
   ```
4. **Node-RED** (optionnel) : importer `iot/node-red/flows.json`. Il relaie les messages signés vers
   `POST /api/devices/ingest` ; la plateforme vérifie la signature, Node-RED ne peut donc rien falsifier.
   Son compte MQTT est en lecture seule : il ne peut pas envoyer de commandes.

Protocole MQTT :

| Topic | Sens | Contenu (JSON signé) |
|---|---|---|
| `securehome/cmd/<device>` | plateforme → ESP32 | `{type:"cmd", device, action, by, ts, nonce, sig}` |
| `securehome/ack/<device>` | ESP32 → plateforme | `{type:"ack", device, cmd_nonce, ok, state, ts, nonce, sig}` |
| `securehome/telemetry/<device>` | ESP32 → plateforme | `{type:"telemetry", device, temperature, humidity, …}` |
| `securehome/heartbeat` | ESP32 → plateforme | `{type:"heartbeat", devices:[…], ts, nonce, sig}` |

Signature : `HMAC-SHA256(clé, JSON trié sans espaces et sans "sig")`.

---

## 8. Limites connues / pistes d'amélioration

- Le serveur de développement Flask ne sert pas en HTTPS : en production, utiliser gunicorn/waitress derrière nginx + certificat.
- `SECRET_KEY` est générée aléatoirement à chaque démarrage si elle n'est pas définie (les sessions sont alors invalidées au redémarrage).
- La mémoire anti-rejeu des nonces est en mémoire vive (suffisant pour une instance unique).
- Pistes : double authentification (TOTP), certificats clients TLS par dispositif, chiffrement de la base, rotation de la clé HMAC.
