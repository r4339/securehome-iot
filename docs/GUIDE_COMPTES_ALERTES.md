# Guide — Comptes, vérification de propriété, alertes WhatsApp et détection de présence

Ce guide décrit les modifications apportées à la plateforme existante (sans changer de technologies :
Flask, SQLite, HTML/CSS/JS, Three.js, MQTT, ESP32). Pour chaque partie : ce qui a changé, les fichiers
concernés et comment le vérifier.

---

## 0. Installation de la mise à jour

**Logiciel :** VS Code, terminal ouvert dans `smart-home-secure`.

1. Arrêter le serveur s'il tourne (`Ctrl + C`).
2. Installer la nouvelle dépendance (`cryptography`, pour chiffrer les données sensibles) :

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

3. Relancer :

```powershell
.venv\Scripts\python run.py
```

Au démarrage, la base existante est **migrée automatiquement** : les nouvelles tables sont créées et les
anciens comptes `admin` / `user` deviennent `admin@securehome.local` / `user@securehome.local`, avec les mêmes mots de passe.

**Vérification :** se connecter avec `admin@securehome.local` / `Admin@2026!` → redirection vers l'**Espace administration**.

---

## 1. Son de l'alarme (correction)

**Problème :** quand l'alarme était activée, la maison 3D affichait une lumière rouge mais aucun son.
Un navigateur ne joue un son que si la page le génère et que l'utilisateur a interagi au moins une fois.

**Correction :** une sirène est générée par la Web Audio API (aucun fichier audio) dès que l'état **confirmé**
du buzzer est « alarme active ». Elle fonctionne sur toutes les pages, pas seulement dans la maison 3D.

| Fichier | Modification |
|---|---|
| `static/js/app.js` | module `siren` : sirène deux tons, déblocage au premier clic, bouton muet mémorisé |
| `templates/base.html` | bouton haut-parleur dans la barre du haut (rouge clignotant pendant l'alarme) |
| `static/js/house3d/house-page.js` | synchronisation rapide (1,5 s) de la sirène avec le buzzer 3D |

**Vérification :** Maison 3D → Alarme → **Activer** → la sirène retentit, le bouton haut-parleur clignote.
**Couper** → silence. Le bouton haut-parleur coupe/rétablit le son localement.
Le buzzer **physique** de l'ESP32 (buzzer actif sur GPIO 25) émet son propre son, indépendamment du navigateur.

---

## 2. Personnage 3D et détection de mouvement

**Principe — simulation et réel strictement séparés :**

| | Simulation (aujourd'hui) | Maison physique |
|---|---|---|
| Qui bouge ? | un personnage virtuel, piloté par le **serveur** | une vraie personne |
| Qui détecte ? | le PIR **virtuel** de l'ESP32 simulé (portée 3,2 m, temporisation 3 s) | le HC-SR501 branché sur l'ESP32 |
| Chemin de l'information | message signé HMAC → hub → règles d'alerte | **identique** |
| Affichage | personnage + zone de détection + badge « SIMULATION » | zone de détection uniquement, pas de personnage |

Le capteur PIR détecte un **mouvement** dans sa zone. Il ne reconnaît ni n'identifie la personne.

| Fichier | Modification |
|---|---|
| `securehome/devices.py` | monde virtuel (`_world_loop`) : marche du visiteur, physique du PIR, règle locale « mouvement + surveillance armée → sirène » (identique au firmware) ; mouvements aléatoires supprimés |
| `securehome/api.py` | `POST /api/simulation/visitor` (connexion obligatoire, refusé en mode réel) ; `world` dans `/api/devices` |
| `static/js/house3d/SmartHouse3D.js` | personnage articulé qui marche, PIR déplacé à l'extérieur au-dessus de la porte, zone de détection au sol |
| `templates/house.html` | carte « Détection de présence » (boutons S'approcher / S'éloigner) |

**Règles appliquées à une détection :**
- surveillance **armée** → alerte **Intrusion potentielle** (critique) : dashboard + WhatsApp, et sirène locale ;
- surveillance **désarmée** → simple événement « Mouvement détecté » dans le journal, sans WhatsApp.

**Vérification :** Maison 3D → **S'approcher de la porte**. Quand le personnage entre dans la zone (≈ 3 m),
la zone passe au rouge, une notification apparaît dans le dashboard, la sirène retentit et une alerte WhatsApp
est préparée (Alertes WhatsApp). Recommencer après avoir désarmé l'alarme : seule une information est journalisée.

---

## 3. Comptes : deux tables, inscription et connexion

### Base de données (`securehome/db.py`)

| Table | Rôle |
|---|---|
| `administrateurs` | admin_id, nom, prenom, email (unique), telephone (unique), password_hash, email_verified, telephone_verified, date_creation, statut, niveau (`admin` / `super_admin`) |
| `utilisateurs` | user_id, nom, prenom, email (unique), telephone (facultatif), password_hash, email_verified, date_creation, statut, maison_id |
| `maisons` | maison_id, libellé, adresse, **titre foncier chiffré + empreinte HMAC + version masquée**, propriétaire, statut de vérification |
| `proprietaires` | propriétaires vérifiés (liés à un compte administrateur) |
| `autorisations_maison` | qui administre quelle maison (propriétaire / gestionnaire, active / révoquée) |
| `demandes_admin` | demandes d'administration : titre, justificatif chiffré, contrôles automatiques, décision |
| `verifications` | jetons e-mail et codes téléphone (**seule leur empreinte SHA-256** est stockée) |
| `notifications`, `regles_alerte`, `parametres` | alertes WhatsApp, règles et anti-spam |

Les mots de passe sont hachés avec **scrypt** (sel aléatoire). Aucun mot de passe, jeton ou code n'est stocké en clair.

### Connexion (`securehome/auth.py`)
Un seul formulaire (e-mail + mot de passe). Le serveur cherche le compte dans `administrateurs` puis
`utilisateurs` : **le rôle vient de la table**, jamais du formulaire.
- administrateur → `/admin` (Espace administration) ;
- utilisateur → `/espace` (Mon espace).

Un compte « en attente », « suspendu » ou « refusé » ne peut pas se connecter.

### Inscription utilisateur — `/register`
Nom, prénom, e-mail, téléphone (facultatif), mot de passe + confirmation →
compte **en attente** → lien de vérification e-mail → un administrateur le **valide** et lui **attribue une de ses maisons**.

### Inscription administrateur — `/register/admin`
Nom, prénom, e-mail, téléphone, mot de passe + confirmation, **numéro du titre foncier**, qualité
(propriétaire / gestionnaire autorisé), **justificatif** (PDF/PNG/JPG, 5 Mo), déclaration sur l'honneur.

Contrôles automatiques côté serveur dès l'envoi :

| Situation | Statut de la demande |
|---|---|
| Titre absent du registre des maisons | **refusée** (information non vérifiable) |
| Maison suspendue | **suspendue** |
| « Propriétaire » alors qu'un autre propriétaire est déjà vérifié | **suspendue** (incohérence) |
| Sinon | en attente → **à examiner** une fois l'e-mail et le téléphone vérifiés |

Activation : **e-mail vérifié + téléphone vérifié + maison au registre + justificatif examiné + approbation**
par un super-administrateur habilité, différent du demandeur. Le serveur revérifie toutes ces conditions au moment
de l'approbation. Les champs `role`, `niveau` ou `statut` éventuellement envoyés par un formulaire sont **ignorés**.

> **Développement :** sans serveur SMTP ni WhatsApp configuré, les e-mails et codes sont déposés dans la
> **boîte de développement** : http://127.0.0.1:5000/dev/boite (accessible uniquement depuis la machine locale).
> À désactiver en production : `DEV_OUTBOX=false`.

**Vérification complète (navigateur privé) :**
1. `/register/admin` → remplir avec le titre `TF-DEMO-2026/01`, qualité **Gestionnaire**, joindre un PDF.
2. `/dev/boite` → ouvrir le lien de vérification e-mail → saisir le code reçu dans la même boîte.
3. Essayer de se connecter → refusé (« en attente de vérification »).
4. Se connecter en `admin@securehome.local` → **Vérifications & maisons** → Examiner → ouvrir le justificatif,
   cocher « J'ai examiné le justificatif », saisir la référence du contrôle → **Approuver**.
5. Le nouvel administrateur peut se connecter : il ne voit que la maison approuvée.

### Gestion des maisons
Super-administrateur → **Vérifications & maisons** → *Registre des maisons* : ajout d'une maison (libellé,
adresse, titre foncier), suspension et réactivation. Un administrateur actif peut demander une **autre maison**
depuis *Mon compte* (même processus de vérification).

---

## 4. Permissions (RBAC) et périmètre

Définies dans `securehome/security.py` (`PERMISSIONS`) et visibles dans **Comptes** › Matrice des permissions.

| | Utilisateur | Administrateur | Super-administrateur |
|---|:-:|:-:|:-:|
| État de la maison, capteurs, 3D | ✔ | ✔ | ✔ |
| Éclairage (LED) | ✔ | ✔ | ✔ |
| Porte, alarme | | ✔ | ✔ |
| Centre de sécurité, alertes, journal complet | | ✔ | ✔ |
| Alertes WhatsApp (réception, historique) | | ✔ | ✔ |
| Gérer les utilisateurs **de ses maisons** | | ✔ | ✔ |
| Gérer les administrateurs, examiner les demandes, registre, règles d'alerte | | | ✔ |
| Ses propres informations, mot de passe | ✔ | ✔ | ✔ |

En plus du rôle, chaque requête vérifie le **périmètre** : un compte ne voit et ne pilote que les dispositifs
des maisons pour lesquelles il a une autorisation valide. Une URL ou une requête API modifiée renvoie **403**,
et la tentative est journalisée.

---

## 5. Alertes WhatsApp

### Fichiers
| Fichier | Rôle |
|---|---|
| `securehome/notifications.py` | `raise_alert()`, règles, anti-spam, file d'envoi, fournisseurs Twilio / Meta / mode test |
| `securehome/security.py`, `auth.py`, `devices.py` | déclenchement des alertes |
| `securehome/admin.py` + `templates/notifications.html` | historique, règles, test |

### Alertes et gravité par défaut
| Type | Déclencheur | Gravité |
|---|---|---|
| Intrusion potentielle | mouvement PIR pendant la surveillance armée | Critique |
| Tentative de connexion non autorisée | connexion à un compte verrouillé, suspendu ou refusé | Moyen |
| Commande sans authentification | `POST /api/devices/*/command` sans session (401) | Moyen |
| Anomalie d'un dispositif | mesure hors plage, commande non confirmée, contenu invalide | Moyen / Faible |
| Déconnexion inattendue | un dispositif passe d'« en ligne » à « hors ligne » | Moyen |
| Événement de sécurité | message falsifié (HMAC invalide), rejeu, CSRF invalide | Critique / Moyen |
| Échecs de connexion multiples | verrouillage après 5 échecs, ou 10 échecs/15 min depuis une IP | Critique |

### Anti-spam
1. Gravité minimale (par défaut **Moyen** : les événements « Faible » restent dans le dashboard).
2. Délai par type et par dispositif (ex. 10 min) : les événements identiques sont **regroupés**
   (« +N événement(s) similaire(s) » dans le message suivant).
3. Plafond par administrateur et par heure (10 par défaut).
4. Les règles sont modifiables par le super-administrateur (page **Alertes WhatsApp**).

### Contenu d'un message
```
🚨 SecureHome — Alerte CRITIQUE
Type : Intrusion potentielle
Date : 04/12/2026 15:42:10
Dispositif : Détecteur PIR (Entrée (extérieur))
Description : Mouvement détecté devant l'entrée par le PIR virtuel (simulation) alors que la surveillance est armée.
Gravité : Critique
[SIMULATION — données de démonstration]
```

### Destinataires
Uniquement les administrateurs **actifs**, avec e-mail **et** téléphone vérifiés, ayant activé les alertes
(Mon compte), et — pour une alerte liée à un dispositif — **autorisés sur la maison** concernée.

### Configurer un envoi réel (fichier `.env`, jamais dans le frontend)
**Option A — Twilio (le plus simple pour une démonstration) :**
1. Créer un compte sur twilio.com → *Messaging* › *Try WhatsApp* (bac à sable).
2. Depuis le WhatsApp de l'administrateur, envoyer le code d'adhésion au numéro du bac à sable.
3. Dans `.env` :
```
WHATSAPP_PROVIDER=twilio
TWILIO_ACCOUNT_SID=ACxxxxxxxx
TWILIO_AUTH_TOKEN=xxxxxxxx
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886
```
**Option B — WhatsApp Business Platform (Cloud API, Meta) :**
1. Créer une application Meta for Developers avec le produit WhatsApp, obtenir le *Phone number ID* et un jeton.
2. Faire approuver un modèle de message `alerte_securite` avec 5 variables : type, date, dispositif, description, gravité
   (et un modèle d'authentification `code_verification` pour les codes de téléphone).
3. Dans `.env` : `WHATSAPP_PROVIDER=meta`, `META_WA_TOKEN`, `META_WA_PHONE_NUMBER_ID`, `META_WA_TEMPLATE`, `META_WA_OTP_TEMPLATE`.

Redémarrer le serveur, puis **Alertes WhatsApp › M'envoyer une alerte de test**. Statuts possibles :
**En attente** → **Envoyée** ou **Échouée** (3 tentatives, erreur affichée). En **mode test**, le statut est
« Mode test » : la plateforme n'affirme jamais avoir envoyé un message qui n'est pas parti.

---

## 6. Sécurité générale — récapitulatif des ajouts

- Rôle déterminé côté serveur ; aucun champ de formulaire ne donne de droits.
- Création initiale contrôlée du premier super-administrateur (configuration serveur).
- Vérification e-mail (jeton 24 h, usage unique) et téléphone (code 6 chiffres, 10 min, 5 essais, renvoi limité).
- Réponses identiques à l'inscription, que l'adresse existe ou non (pas d'énumération des comptes).
- Limitation : 5 inscriptions par heure et par adresse IP.
- Titre foncier : chiffré (Fernet) + empreinte HMAC pour la recherche ; justificatifs chiffrés sur disque ;
  types réellement vérifiés (signature du fichier) ; consultation réservée aux vérificateurs et journalisée.
- Clé de chiffrement : `DATA_ENCRYPTION_KEY` (ou `instance/data.key` en développement, exclu de git).
- Secrets WhatsApp / SMTP uniquement dans `.env`.
- MQTT : nouveau topic `securehome/state/+` (changements d'état locaux signés), ajouté à l'ACL Mosquitto.

---

## 7. Tests automatisés

```powershell
.venv\Scripts\python -m pytest -v
```

`tests/test_accounts.py` (12 tests) vérifie notamment : un formulaire public ne peut pas attribuer le rôle admin,
un titre inconnu est refusé, le titre n'est jamais stocké en clair, le processus complet de vérification
(e-mail → code → examen → approbation), l'impossibilité d'approuver sa propre demande, le périmètre par maison,
l'alerte WhatsApp sur commande non authentifiée avec anti-spam, l'absence d'envoi aux numéros non vérifiés,
et la chaîne visiteur → PIR → intrusion → sirène.

---

## 8. Clavier à code de la porte d'entrée

**Principe (comme une centrale d'alarme) :**

| Situation | Résultat |
|---|---|
| Surveillance armée + mouvement PIR devant la porte | **délai d'entrée** (30 s) : pas d'alarme, le code est attendu |
| Bon code (dans le délai ou à tout moment) | surveillance **désarmée**, sirène coupée, **porte ouverte** (refermeture auto. 20 s) — aucune alerte |
| 3 codes erronés (réglable 2 à 5) | **sirène** + **alerte d'intrusion** (e-mail Gmail / WhatsApp), clavier **bloqué 5 min** |
| Délai écoulé sans bon code | sirène + alerte d'intrusion |
| Surveillance désarmée | simple information dans le journal |

| Fichier | Rôle |
|---|---|
| `securehome/keypad.py` | logique : délai d'entrée, vérification du code, compteur d'erreurs, blocage |
| `securehome/devices.py` | messages `keypad` signés, exécution des commandes (désarmer, ouvrir, sirène) |
| `securehome/api.py` | `POST /api/simulation/keypad` (clavier virtuel), `PUT /api/door-code` (réglage du code) |
| `static/js/house3d/*`, `templates/house.html` | clavier 3D avec voyant, pavé numérique, compte à rebours |
| `iot/esp32/.../securehome_esp32.ino` | clavier 4×4 physique (lignes 13/14/16/17, colonnes 32/33/19/23) |

**Définir le code :** Maison 3D › Clavier à code › « Définir le code d'accès » (administrateur) :
code de 4 à 8 chiffres (les suites évidentes sont refusées), confirmation, nombre d'essais, délai d'entrée,
et **mot de passe du compte** pour confirmer.

**Sécurité :** seule une empreinte scrypt du code est stockée ; le code n'apparaît dans aucun journal ;
la saisie voyage dans un message signé HMAC (ESP32 → plateforme) ; anti force brute par blocage.
En mode réel, si le réseau est coupé, l'ESP32 déclenche lui-même la sirène après 45 s sans désarmement.

**Démonstration :** armer la surveillance → « S'approcher de la porte » → compte à rebours →
(a) saisir le bon code : porte ouverte, pas d'alarme ; (b) saisir 3 mauvais codes : sirène + e-mail d'intrusion.

## 9. Liens de vérification par e-mail

L'e-mail contient deux liens :
- **« Sur l'ordinateur où fonctionne SecureHome »** (`http://127.0.0.1:5000/…`) : fonctionne toujours, sur le PC ;
- **« Depuis un téléphone connecté au même Wi-Fi »** (`APP_LAN_URL`, ex. `http://192.168.1.5:5000/…`) :
  nécessite que le pare-feu Windows autorise l'application (réseau Wi-Fi en profil **Privé**).
