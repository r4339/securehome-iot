
# SecureHome IoT — Sécurisation des dispositifs IoT dans un réseau domestique intelligent

Plateforme web de supervision et de contrôle d'une maison intelligente basée sur un ESP32, centrée sur la cybersécurité : authentification, contrôle d'accès par rôles (RBAC), commandes signées HMAC-SHA256, communications sécurisées par TLS et journalisation des événements.

Le projet permet de contrôler les dispositifs physiques depuis une interface web intégrant un jumeau numérique 3D de la maison.

> **Mode simulation** : lorsque SIMULATION_MODE=true, un ESP32 virtuel produit les données. Les dispositifs simulés sont identifiés dans l'interface. L'ESP32 virtuel utilise le même protocole applicatif que le firmware physique : signature HMAC, ACK et heartbeat.

---

## 1. Démarrage rapide

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

Ouvrir :

- HTTP : http://127.0.0.1:5000
- HTTPS : https://127.0.0.1:5000 après configuration des certificats (section 9).

### Comptes de démonstration

| Compte | Rôle |
|---|---|
| admin@securehome.local | Super-administrateur, propriétaire de la maison de démonstration |
| user@securehome.local | Utilisateur standard : consultation et contrôle de l'éclairage |

Les mots de passe sont configurés côté serveur. Les comptes sont créés au premier lancement dans la base de données `instance/smarthome.db`.

La création du premier super-administrateur est contrôlée côté serveur et ne peut pas être effectuée directement depuis un formulaire public.

Les paramètres personnels doivent être définis dans le fichier `.env`, créé à partir de `.env.example`.

### Tests automatisés

```bash
python -m pytest -v
```

Les tests automatisés couvrent notamment :

- Authentification.
- Contrôle d'accès RBAC.
- Protection CSRF.
- Validation des commandes.
- Protection contre les attaques par force brute.
- Hachage des mots de passe.
- Signature HMAC.
- Protection contre les attaques par rejeu.
- Cycle commande et acquittement ACK.
- Gestion des comptes et des autorisations.
- Alertes de sécurité.

Guides complémentaires :

- [Guide de la maison 3D](docs/GUIDE_MAISON_3D.md)
- [Guide des comptes et alertes](docs/GUIDE_COMPTES_ALERTES.md)

---

## 2. Architecture du système

```text
                 Navigateur Web
                        |
                 HTTPS / TLS
                        |
                 Flask + SQLite
                        |
              Commandes signées HMAC
                        |
              MQTT sécurisé (8883)
                        |
                Broker Mosquitto
                  /           \
                 /             \
              ESP32          Node-RED
                |           Supervision
                |
      Capteurs et actionneurs
```

### Composants principaux

- **Flask** : serveur web, authentification, gestion des utilisateurs et API REST.
- **SQLite** : stockage des comptes, autorisations et événements.
- **Mosquitto** : broker MQTT assurant les échanges entre les composants.
- **ESP32** : microcontrôleur chargé de contrôler les dispositifs physiques.
- **Node-RED** : supervision des mesures et des états des dispositifs.
- **Three.js** : représentation 3D de la maison intelligente.

La plateforme communique directement avec le broker Mosquitto.

Node-RED est configuré en lecture seule. Il ne transmet aucune commande aux actionneurs.

Les commandes distantes sont générées par la plateforme web après vérification des permissions de l'utilisateur, puis signées avant leur transmission à l'ESP32.

### Arborescence du projet

```text
securehome-iot/
├── run.py
├── config.py
├── requirements.txt
├── .env.example
├── .gitignore
├── securehome/
│   ├── __init__.py
│   ├── auth.py
│   ├── security.py
│   ├── api.py
│   ├── devices.py
│   ├── views.py
│   └── db.py
├── templates/
├── static/
├── docs/
├── presentation/
└── iot/
    ├── esp32/
    │   └── SmartHome_HMAC/
    │       ├── SmartHome_HMAC.ino
    │       └── secrets.example.h
    ├── node-red/
    │   └── SmartHome_NodeRED.json
    └── mosquitto/
        ├── smart_home.conf
        └── acl.txt
```

Cette arborescence présente les principaux fichiers utilisés dans la version finale de la maquette.

---

## 3. Mesures de cybersécurité

| Menace | Contre-mesure |
|---|---|
| Vol de mots de passe | Hachage scrypt avec sel |
| Attaque par force brute | Verrouillage temporaire après cinq tentatives incorrectes sur la plateforme |
| Accès non autorisé | Authentification et contrôle d'accès RBAC |
| Vol de session | Cookies HttpOnly, SameSite et Secure en HTTPS |
| Attaque CSRF | Jetons CSRF associés aux sessions |
| Attaque XSS | Échappement des données et Content-Security-Policy |
| Injection SQL | Requêtes SQL paramétrées |
| Interception du trafic web | HTTPS |
| Interception du trafic MQTT | MQTT sur TLS, port 8883 |
| Falsification des commandes | HMAC-SHA256 |
| Attaque par rejeu | Nonce unique et horodatage |
| Accès non autorisé au broker | Authentification MQTT |
| Publication MQTT non autorisée | Listes de contrôle d'accès ACL |
| Faux messages des capteurs | Télémétrie signée HMAC |
| Intrusion physique | Clavier à code et alarme sonore |
| Absence de traçabilité | Journalisation des événements |

### 3.1. Authentification et RBAC

Le système distingue plusieurs niveaux de privilèges.

L'utilisateur standard peut consulter les informations et contrôler les dispositifs autorisés, notamment l'éclairage.

L'administrateur dispose de permissions supplémentaires, notamment :

- Ouverture et fermeture de la porte.
- Activation et désactivation du buzzer.
- Consultation des événements de sécurité.
- Gestion des utilisateurs selon ses autorisations.

Les permissions sont vérifiées côté serveur et non uniquement dans l'interface graphique.

### 3.2. Sécurisation des communications MQTT

Les communications MQTT utilisent le protocole TLS sur le port 8883.

Le port MQTT non chiffré 1883 est désactivé dans la configuration finale du broker.

Les connexions anonymes sont interdites.

Trois comptes MQTT distincts sont utilisés :

- `platform`
- `esp32`
- `nodered`

Chaque compte possède ses propres identifiants et permissions.

### 3.3. Contrôle d'accès MQTT avec ACL

Les ACL appliquent le principe du moindre privilège.

| Client MQTT | Permissions |
|---|---|
| Platform | Publication des commandes signées et réception des données |
| ESP32 | Réception des commandes et publication des mesures, états et acquittements |
| Node-RED | Lecture des topics de supervision uniquement |

Node-RED ne peut pas publier de commandes vers les actionneurs.

L'ESP32 ne peut pas publier sur les topics réservés aux commandes de la plateforme.

Les connexions anonymes et les publications non autorisées sont refusées par Mosquitto.

### 3.4. Signature HMAC-SHA256

Les commandes transmises à l'ESP32 sont signées à l'aide de HMAC-SHA256.

La signature est calculée à partir :

- Du contenu du message.
- D'une clé secrète partagée entre la plateforme et l'ESP32.

L'ESP32 recalcule la signature et vérifie sa validité avant d'exécuter une commande.

Un message dont la signature est invalide est rejeté.

HMAC garantit l'intégrité et l'authenticité des messages signés. Il ne réalise pas leur chiffrement.

Le chiffrement des communications est assuré par TLS.

### 3.5. Protection contre les attaques par rejeu

Chaque message signé contient :

- Un horodatage `ts`.
- Un identifiant aléatoire unique `nonce`.
- Une signature `sig`.

L'ESP32 vérifie que l'horodatage appartient à une fenêtre temporelle autorisée de ±60 secondes.

Les nonces déjà utilisés sont mémorisés temporairement afin d'empêcher la réutilisation d'une commande précédemment acceptée.

La synchronisation temporelle de l'ESP32 est assurée par NTP.

### 3.6. Acquittement des commandes

Après l'exécution d'une commande, l'ESP32 transmet un acquittement signé ACK.

La plateforme vérifie cet acquittement avant de confirmer l'exécution de la commande.

En l'absence d'ACK, la commande est considérée comme non confirmée.

Les messages heartbeat permettent également de vérifier périodiquement la disponibilité des dispositifs.

---

## 4. Maquette physique

La maquette physique finale est composée des éléments suivants :

| Composant | Fonction | Broche ESP32 |
|---|---|---|
| ESP32 DevKit V1 | Contrôle et communication Wi-Fi | — |
| DHT11 | Mesure de température et d'humidité | GPIO 4 |
| LED | Simulation de l'éclairage | GPIO 21 |
| Buzzer | Alarme sonore | GPIO 19 |
| Servomoteur SG90 | Ouverture et fermeture de la porte | GPIO 18 |
| LCD 16x2 I2C | Affichage local des informations | SDA 23 / SCL 22 |
| Clavier matriciel | Authentification physique | GPIO 16, 17, 5 et 15 |
| Résistance 220 ohms | Protection de la LED | — |
| Breadboard | Montage électronique | — |

Les composants sont reliés à une masse commune GND.

Le servomoteur nécessite une alimentation 5 V adaptée à sa consommation.

Le capteur PIR et la deuxième LED ne font pas partie de la maquette physique finale.

### 4.1. Capteur DHT11

Le capteur DHT11 mesure périodiquement :

- La température ambiante.
- L'humidité ambiante.

Les mesures sont publiées via MQTT et affichées sur la plateforme web ainsi que dans Node-RED.

### 4.2. Éclairage

La LED représente l'éclairage de la maison.

Elle peut être commandée depuis l'interface web par un utilisateur disposant des permissions nécessaires.

### 4.3. Porte intelligente

Le servomoteur représente le mécanisme d'ouverture et de fermeture de la porte.

La porte peut être ouverte :

- Depuis l'interface web par un administrateur autorisé.
- Localement à l'aide du clavier et d'un code valide.

### 4.4. Clavier et détection d'intrusion

Le clavier permet de saisir un code d'accès local.

Lorsqu'un code correct est saisi, la porte s'ouvre.

Après trois tentatives incorrectes :

1. Le buzzer physique se déclenche.
2. L'état de l'alarme est transmis à la plateforme.
3. Le buzzer virtuel reflète l'état de l'alarme.
4. Un événement d'intrusion signé est envoyé à la plateforme.

L'administrateur peut désactiver le buzzer depuis l'interface web et réinitialiser le compteur des tentatives incorrectes.

Le code secret du clavier est conservé dans le fichier local `secrets.h`.

Le code saisi n'est pas publié dans les topics MQTT de supervision.

### 4.5. Écran LCD

L'écran LCD affiche localement les informations et les messages liés au fonctionnement de la maquette.

Il permet notamment de fournir un retour à l'utilisateur lors de la saisie du code d'accès.

Dans la version physique actuelle, son affichage n'est pas synchronisé avec l'écran LCD virtuel de la plateforme.

---

## 5. Maison intelligente 3D

La plateforme intègre une représentation 3D de la maison réalisée avec Three.js.

Cette représentation constitue un jumeau numérique simplifié de la maquette physique.

Elle permet notamment :

- La visualisation des différentes pièces.
- La consultation des dispositifs connectés.
- Le contrôle de l'éclairage.
- L'ouverture et la fermeture de la porte.
- La visualisation de l'état du buzzer.
- La consultation des mesures de température et d'humidité.
- La visualisation de la disponibilité des dispositifs.

Les dispositifs physiques pris en charge sont synchronisés avec leurs équivalents virtuels.

Certains dispositifs présents dans la représentation 3D ne sont pas installés dans la maquette physique finale.

---

## 6. Comptes, vérification de propriété et alertes

### 6.1. Gestion des comptes

Le système utilise deux tables distinctes :

- `administrateurs`
- `utilisateurs`

Le rôle est déterminé côté serveur.

L'inscription d'un utilisateur nécessite une vérification de son adresse e-mail et une validation par un administrateur.

L'inscription d'un administrateur nécessite une vérification de propriété et une approbation par un super-administrateur.

### 6.2. Vérification de propriété

La vérification de propriété repose notamment sur :

- Le titre foncier.
- Un justificatif de propriété.
- La vérification de l'adresse e-mail.
- La validation du dossier.
- La confirmation du numéro de téléphone.

Chaque administrateur ne peut accéder qu'aux maisons pour lesquelles il dispose d'une autorisation.

### 6.3. Protection des données sensibles

Les données sensibles, notamment les informations de propriété et les justificatifs, sont protégées par des mécanismes de chiffrement.

Le projet utilise notamment Fernet pour le chiffrement de certaines données et HMAC pour la recherche par empreinte.

### 6.4. Alertes par e-mail

La plateforme prévoit l'envoi d'alertes par e-mail en cas de :

- Tentatives de connexion incorrectes.
- Accès non autorisé.
- Commandes refusées.
- Intrusion physique.
- Anomalies de sécurité.
- Déconnexion de dispositifs.

Les alertes sont destinées aux administrateurs vérifiés de la maison concernée.

L'envoi utilise SMTP avec Gmail.

Des mécanismes de limitation des notifications permettent de réduire les envois répétitifs.

Sans configuration SMTP, la plateforme utilise le mode test.

Le canal WhatsApp n'est pas utilisé dans la version finale.

La réception effective de l'e-mail associé aux trois tentatives incorrectes sur le clavier physique reste à confirmer.

---

## 7. Configuration du matériel réel

### 7.1. Configuration de Mosquitto

Installer Mosquitto et utiliser les fichiers suivants :

```text
iot/mosquitto/smart_home.conf
iot/mosquitto/acl.txt
```

Créer les comptes MQTT avec `mosquitto_passwd` :

```cmd
mosquitto_passwd -c passwords.txt platform
mosquitto_passwd passwords.txt esp32
mosquitto_passwd passwords.txt nodered
```

L'option `-c` doit uniquement être utilisée lors de la création initiale du fichier, car elle écrase un fichier existant.

Les certificats TLS doivent être générés localement avec OpenSSL.

Le dossier des certificats contient notamment :

```text
certs/
├── ca.crt
├── ca.key
├── server.crt
└── server.key
```

- `ca.crt` : certificat public de l'autorité de certification.
- `ca.key` : clé privée de l'autorité de certification.
- `server.crt` : certificat du serveur Mosquitto.
- `server.key` : clé privée du serveur Mosquitto.

Le certificat serveur doit contenir dans son SAN les adresses IP utilisées par les clients MQTT.

Les clés privées ne doivent jamais être publiées sur GitHub.

La configuration finale utilise le port 8883 avec TLS et vérification du certificat serveur.

L'authentification des clients repose sur leurs identifiants MQTT et les ACL. Les certificats clients ne sont pas obligatoires dans cette version.

Les chemins des certificats et les adresses IP doivent être adaptés à chaque environnement.

### 7.2. Configuration de l'ESP32

Ouvrir le programme :

```text
iot/esp32/SmartHome_HMAC/SmartHome_HMAC.ino
```

Installer les bibliothèques Arduino suivantes :

- PubSubClient
- ArduinoJson 7
- DHT sensor library
- Adafruit Unified Sensor
- ESP32Servo
- LiquidCrystal_I2C

Copier le fichier :

```text
secrets.example.h
```

Vers :

```text
secrets.h
```

Renseigner les paramètres personnels :

```cpp
#pragma once

#define WIFI_PASS "YOUR_WIFI_PASSWORD"
#define HMAC_KEY "YOUR_HMAC_KEY"
#define MQTT_PASSWORD "YOUR_MQTT_PASSWORD"
#define KEYPAD_CODE "YOUR_KEYPAD_CODE"
```

Adapter également :

- Le SSID du réseau Wi-Fi.
- L'adresse IP du broker MQTT.
- Le certificat public CA utilisé par l'ESP32.

Le port MQTT utilisé est 8883.

La clé HMAC doit être identique à celle configurée dans le fichier `.env` de la plateforme.

Sélectionner la carte ESP32 dans Arduino IDE, sélectionner le port COM correspondant et téléverser le programme.

### 7.3. Configuration de la plateforme web

Créer un fichier `.env` à partir de `.env.example`.

Configurer les paramètres suivants pour utiliser le matériel réel :

```ini
SIMULATION_MODE=false
MQTT_ENABLED=true
MQTT_HOST=127.0.0.1
MQTT_PORT=8883
MQTT_USERNAME=platform
MQTT_PASSWORD=YOUR_MQTT_PASSWORD
MQTT_TLS=true
MQTT_CA_CERT=C:/Program Files/Mosquitto/certs/ca.crt

DEVICE_HMAC_KEY=YOUR_SHARED_HMAC_KEY
SECRET_KEY=YOUR_RANDOM_SECRET_KEY
```

Les valeurs secrètes doivent être remplacées par des valeurs personnelles suffisamment robustes.

Le fichier `.env` ne doit jamais être publié sur GitHub.

### 7.4. Configuration de Node-RED

Importer le fichier :

```text
iot/node-red/SmartHome_NodeRED.json
```

Configurer le broker MQTT :

- Serveur : 127.0.0.1
- Port : 8883
- TLS : activé
- Utilisateur : nodered
- Mot de passe : mot de passe du compte nodered
- Certificat CA : certificat public de l'autorité de certification
- Vérification du certificat serveur : activée

Node-RED est utilisé exclusivement pour la supervision.

Il reçoit les informations suivantes :

| Topic MQTT | Information |
|---|---|
| maison/temperature | Température |
| maison/humidite | Humidité |
| maison/led/etat | État de la LED |
| maison/porte/etat | État de la porte |
| maison/buzzer/etat | État du buzzer |
| maison/porte/auth | Résultat de l'authentification physique |
| maison/esp32/test | Message de connexion ESP32 |

Aucun nœud de publication de commandes vers les actionneurs n'est nécessaire.

---

## 8. Protocole MQTT et démarrage du système

### 8.1. Topics MQTT sécurisés

| Topic | Direction | Fonction |
|---|---|---|
| securehome/cmd/+ | Plateforme vers ESP32 | Commandes signées |
| securehome/ack/+ | ESP32 vers plateforme | Acquittements signés |
| securehome/telemetry/+ | ESP32 vers plateforme | Mesures signées |
| securehome/heartbeat | ESP32 vers plateforme | Disponibilité des dispositifs |
| securehome/state/+ | ESP32 vers plateforme | États des dispositifs |
| securehome/keypad | ESP32 vers plateforme | Événements liés au clavier |

### 8.2. Structure d'une commande signée

```json
{
  "type": "cmd",
  "device": "led",
  "action": "on",
  "by": "utilisateur",
  "ts": 1796911200,
  "nonce": "0123456789abcdef",
  "sig": "SIGNATURE_HMAC_SHA256"
}
```

Cet exemple illustre uniquement la structure du message.

L'horodatage, le nonce et la signature sont générés lors de l'envoi réel de la commande.

La signature est calculée sur le JSON canonique, avec les clés triées, sans espaces superflus et sans le champ `sig`.

### 8.3. Démarrage sous Windows

Le fonctionnement complet nécessite trois terminaux distincts.

#### Terminal 1 — Mosquitto

Ouvrir une invite de commandes en tant qu'administrateur.

```cmd
cd "C:\Program Files\Mosquitto"
```

Si le service Mosquitto utilise déjà le port :

```cmd
net stop mosquitto
```

Lancer ensuite le broker :

```cmd
mosquitto -c smart_home.conf -v
```

#### Terminal 2 — Node-RED

```cmd
node-red
```

Accéder à :

```text
http://127.0.0.1:1880
```

#### Terminal 3 — Plateforme web

Se placer dans le dossier du projet :

```cmd
cd chemin\vers\securehome-iot
```

Activer l'environnement virtuel :

```cmd
.venv\Scripts\activate
```

Lancer la plateforme :

```cmd
python run.py
```

Accéder à :

```text
https://127.0.0.1:5000
```

Cette adresse HTTPS nécessite la configuration décrite dans la section suivante.

Brancher et alimenter l'ESP32 pour utiliser les dispositifs physiques.

Le PC et l'ESP32 doivent être connectés à un réseau permettant leur communication.

Les trois terminaux doivent rester ouverts pendant le fonctionnement du système.

---

## 9. Configuration HTTPS locale sous Windows

HTTPS permet de protéger les communications entre le navigateur et la plateforme web.

Cette configuration est distincte du TLS utilisé par Mosquitto.

### 9.1. Création des certificats

Depuis le dossier du projet :

```cmd
mkdir instance\certs
cd instance\certs
```

Générer un certificat autosigné et une clé privée avec OpenSSL.

Exemple sous Windows avec OpenSSL fourni par Git :

```cmd
"C:\Program Files\Git\usr\bin\openssl.exe" req -x509 -newkey rsa:2048 -sha256 -days 365 -nodes -keyout key.pem -out cert.pem -subj "/CN=SecureHome" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
```

Pour permettre un accès HTTPS depuis un téléphone, ajouter également l'adresse IP Wi-Fi du PC dans le SAN lors de la génération du certificat.

Les fichiers obtenus sont :

```text
instance/certs/cert.pem
instance/certs/key.pem
```

### 9.2. Configuration du fichier .env

Ajouter ou adapter les paramètres suivants :

```ini
SSL_CERT_FILE=instance/certs/cert.pem
SSL_KEY_FILE=instance/certs/key.pem
SESSION_COOKIE_SECURE=true
APP_BASE_URL=https://127.0.0.1:5000
HOST=0.0.0.0
APP_LAN_URL=auto
```

Le paramètre `SESSION_COOKIE_SECURE=true` impose l'utilisation d'une connexion HTTPS pour les cookies de session.

Le paramètre `HOST=0.0.0.0` permet au serveur d'écouter sur les interfaces réseau disponibles.

Pour limiter l'accès au PC local, utiliser :

```ini
HOST=127.0.0.1
```

### 9.3. Lancement du serveur HTTPS

Revenir dans le dossier principal du projet, activer l'environnement virtuel puis lancer :

```cmd
python run.py
```

Accéder à :

```text
https://127.0.0.1:5000
```

### 9.4. Accès depuis un téléphone

Le téléphone et le PC doivent être connectés au même réseau Wi-Fi.

Identifier l'adresse IPv4 du PC :

```cmd
ipconfig
```

Depuis le téléphone, accéder à :

```text
https://ADRESSE_IP_DU_PC:5000
```

Le pare-feu Windows doit autoriser les connexions nécessaires sur le port 5000.

L'adresse IP utilisée doit être présente dans le SAN du certificat.

### 9.5. Certificat autosigné

Un certificat autosigné n'est pas automatiquement reconnu comme fiable par les navigateurs.

Le navigateur peut donc afficher un avertissement même lorsque le serveur utilise HTTPS.

Pour éviter cet avertissement, le certificat doit être reconnu comme fiable par le client et correspondre à l'adresse utilisée.

Il ne faut pas désactiver la vérification des certificats.

Cette configuration est destinée aux tests locaux.

En production, il est recommandé d'utiliser un serveur WSGI adapté derrière un reverse proxy HTTPS avec un certificat délivré par une autorité de certification reconnue.

---

## 10. Scénarios de démonstration

### Scénario 1 — Contrôle de l'éclairage

- Se connecter avec un utilisateur autorisé.
- Allumer la LED depuis la plateforme.
- Vérifier l'allumage de la LED physique.
- Vérifier l'état dans Node-RED.
- Éteindre la LED.

### Scénario 2 — Contrôle d'accès RBAC

- Se connecter avec un utilisateur standard.
- Essayer d'accéder aux fonctionnalités réservées aux administrateurs.
- Vérifier que les commandes non autorisées sont refusées côté serveur.

### Scénario 3 — Ouverture de la porte

- Se connecter avec un administrateur.
- Envoyer une commande d'ouverture.
- Vérifier la rotation du servomoteur.
- Vérifier la confirmation de l'état dans la plateforme.

### Scénario 4 — Authentification physique

- Saisir un code correct sur le clavier.
- Valider le code.
- Vérifier l'ouverture de la porte.
- Vérifier le résultat de l'authentification dans Node-RED.

### Scénario 5 — Tentative d'intrusion

- Saisir trois codes incorrects.
- Vérifier le déclenchement du buzzer physique.
- Vérifier l'activation du buzzer virtuel.
- Vérifier l'événement d'intrusion.
- Désactiver le buzzer depuis le compte administrateur.

### Scénario 6 — Connexion MQTT anonyme

Essayer de se connecter au broker sans identifiants.

Résultat attendu : connexion refusée.

### Scénario 7 — Vérification des ACL

Essayer de publier une commande avec le compte MQTT Node-RED.

Résultat attendu : publication refusée par Mosquitto.

Le même principe s'applique au compte ESP32 lorsqu'il tente de publier sur un topic réservé aux commandes de la plateforme.

### Scénario 8 — Falsification d'une commande

Tester un message dont la signature HMAC est invalide dans l'environnement de démonstration.

Résultat attendu : rejet de la commande et absence d'action physique.

### Scénario 9 — Attaque par rejeu

Tester la réutilisation d'un message signé précédemment accepté.

Résultat attendu : rejet du nonce déjà utilisé.

### Scénario 10 — Analyse du trafic avec Wireshark

Comparer les communications MQTT non chiffrées de la phase initiale avec les communications TLS de la configuration finale.

Filtres Wireshark :

```text
tcp.port == 1883
```

```text
tcp.port == 8883
```

```text
tls
```

Dans la configuration finale, les données MQTT sont transportées dans des communications TLS chiffrées.

Le contenu des messages MQTT n'est pas directement lisible dans une capture réseau ordinaire sans les secrets de session nécessaires au déchiffrement.

### Scénario 11 — Perte de connexion

Déconnecter l'ESP32 et vérifier que les dispositifs concernés deviennent indisponibles après expiration du délai de surveillance.

Les commandes nécessitant un dispositif connecté doivent être refusées.

---

## 11. Protection des secrets et gestion GitHub

Les informations sensibles sont séparées du code source.

Les fichiers suivants ne doivent jamais être publiés :

```text
.env
secrets.h
passwords.txt
instance/
*.key
*.pem
*.bak
```

Le fichier `.gitignore` permet d'exclure ces éléments du suivi Git lorsqu'ils ne sont pas déjà suivis.

Les fichiers modèles peuvent être publiés :

```text
.env.example
secrets.example.h
```

Ces fichiers contiennent uniquement des exemples et des valeurs à remplacer.

Les mots de passe Wi-Fi, mots de passe MQTT, codes du clavier, clés HMAC, clés privées et identifiants SMTP doivent être conservés localement.

Toute information secrète accidentellement divulguée doit être remplacée.

---

## 12. Limites et perspectives d'amélioration

Le projet constitue un prototype fonctionnel de maison intelligente sécurisée.

Certaines améliorations peuvent être envisagées :

- Utilisation d'un certificat HTTPS reconnu publiquement.
- Authentification multifacteur TOTP.
- Authentification mutuelle TLS avec certificats clients.
- Rotation périodique des clés HMAC.
- Gestion centralisée des secrets.
- Persistance de la protection anti-rejeu.
- Persistance du compteur des tentatives incorrectes.
- Verrouillage temporaire du clavier après plusieurs échecs.
- Ajout de nouveaux capteurs et actionneurs.
- Synchronisation de l'écran LCD physique avec l'interface web.
- Déploiement sur un serveur de production.
- Amélioration de la disponibilité du système.

La clé HMAC est actuellement partagée entre l'ESP32 et la plateforme. Elle ne se renouvelle pas automatiquement.

Les clés de session TLS sont négociées lors de l'établissement des communications sécurisées.

La mémoire des nonces et le compteur des tentatives incorrectes sont conservés en mémoire vive.

Le fonctionnement du matériel réel dépend également de la disponibilité du réseau Wi-Fi, du broker MQTT et de la synchronisation temporelle NTP.

En cas de changement d'adresse IP, les paramètres du broker, du firmware, du pare-feu et des certificats doivent être adaptés si nécessaire.

---

## 13. Technologies utilisées

- ESP32
- Arduino IDE
- C/C++
- Python
- Flask
- SQLite
- MQTT
- Eclipse Mosquitto
- Node-RED
- TLS
- HTTPS
- OpenSSL
- HMAC-SHA256
- HTML
- CSS
- JavaScript
- Bootstrap
- Three.js
- Chart.js
- Wireshark
- Git et GitHub

---

## 14. Conclusion

SecureHome IoT propose une architecture de maison intelligente intégrant plusieurs niveaux de sécurité.

La combinaison de l'authentification, du contrôle d'accès RBAC, des ACL MQTT, du chiffrement TLS, de la signature HMAC-SHA256 et de la protection anti-rejeu permet de renforcer la sécurité des échanges entre la plateforme web et les dispositifs physiques.

L'intégration de l'ESP32, de Node-RED et du jumeau numérique 3D permet de superviser et de contrôler les équipements tout en illustrant les principales problématiques de cybersécurité dans les environnements IoT.

---

Projet académique réalisé dans le cadre du module IoT et Smart Cities.

École Nationale des Sciences Appliquées de Marrakech (ENSA Marrakech).

Filière : Réseaux, Systèmes et Services Programmables (RSSP).
