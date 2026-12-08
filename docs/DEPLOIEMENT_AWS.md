# Déploiement de SecureHome sur AWS — guide pas à pas

Résultat : l'application est accessible à tous par un **nom** (ex. `https://securehome-rokia.duckdns.org`),
en **HTTPS** (certificat Let's Encrypt reconnu par tous les navigateurs et téléphones), 24 h/24.

```
Visiteurs ──HTTPS 443──► nginx (proxy, certificat) ──► gunicorn 127.0.0.1:8000 ──► SecureHome (Flask + SQLite)
                         Serveur AWS EC2 Ubuntu 24.04 · pare-feu : 22 (vous), 80, 443
```

Durée : environ 1 h la première fois. Ce que **vous seul(e)** pouvez faire : créer le compte AWS
(carte bancaire demandée), le nom de domaine, et saisir vos mots de passe.

---

## Étape 1 — Compte AWS et alerte de budget
1. Créer un compte sur **aws.amazon.com** (l'offre gratuite / les crédits des nouveaux comptes couvrent
   un petit serveur ; vérifier les conditions actuelles sur la page *AWS Free Tier*).
2. Activer l'authentification à deux facteurs (MFA) sur le compte : *Security credentials › MFA*.
3. **Billing › Budgets › Create budget** : budget mensuel de 5 $ avec alerte e-mail. Vous serez prévenu(e)
   avant toute dépense.
4. En haut à droite, choisir une région proche : **Europe (Paris) eu-west-3**.

## Étape 2 — Créer le serveur (EC2)
**EC2 › Launch instance** :

| Champ | Valeur |
|---|---|
| Name | `securehome` |
| Image (AMI) | **Ubuntu Server 24.04 LTS** |
| Instance type | **t3.micro** (ou t2.micro), marqué « Free tier eligible » |
| Key pair | *Create new key pair* › nom `securehome-key`, type RSA, format **.pem** → le fichier se télécharge : gardez-le précieusement, il remplace le mot de passe |
| Network settings › Firewall | *Create security group* : cocher **SSH** (source **My IP** uniquement), **HTTPS** et **HTTP** (source Anywhere) |
| Storage | 20 Gio gp3 |

Cliquer **Launch instance**. Ne jamais ouvrir les ports 5000 ou 8000 : seul nginx (80/443) est public.

## Étape 3 — Adresse IP fixe (Elastic IP)
**EC2 › Elastic IPs › Allocate** puis **Actions › Associate** avec l'instance `securehome`.
Notez cette adresse (ex. `13.38.xx.xx`) : elle ne changera plus.

## Étape 4 — Le nom de domaine
**Gratuit (recommandé pour le projet) — DuckDNS :**
1. Aller sur **duckdns.org**, se connecter (compte Google/GitHub).
2. Créer un sous-domaine, ex. `securehome-rokia` → `securehome-rokia.duckdns.org`.
3. Dans « current ip », saisir l'**Elastic IP** de l'étape 3, puis *update ip*.

**Payant (~12 $/an) — Route 53 :** *Route 53 › Register domain*, puis créer un enregistrement **A**
vers l'Elastic IP.

Vérifier depuis le PC (PowerShell) : `nslookup securehome-rokia.duckdns.org` doit renvoyer l'Elastic IP.

## Étape 5 — Se connecter au serveur depuis Windows
Dans PowerShell (le client SSH est intégré à Windows) :

```powershell
icacls "$HOME\Downloads\securehome-key.pem" /inheritance:r /grant:r "$($env:USERNAME):(R)"
```
```powershell
ssh -i "$HOME\Downloads\securehome-key.pem" ubuntu@VOTRE_ELASTIC_IP
```
Répondre `yes` à la première connexion. Vous êtes maintenant sur le serveur (invite `ubuntu@ip-…`).

## Étape 6 — Installer SecureHome (sur le serveur)
```bash
curl -fsSLo install.sh https://raw.githubusercontent.com/r4339/securehome-iot/main/deploy/install.sh
sudo bash install.sh securehome-rokia.duckdns.org
```
Le premier lancement installe tout, génère les clés secrètes et crée `/opt/securehome/.env`, puis s'arrête.

## Étape 7 — Compléter la configuration
```bash
sudo nano /opt/securehome/.env
```
À renseigner (déplacement avec les flèches, `Ctrl+O` puis Entrée pour enregistrer, `Ctrl+X` pour quitter) :

| Clé | Valeur |
|---|---|
| `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PHONE`, `SEED_ADMIN_PASSWORD` | **vos vraies informations** : ce sera le seul super-administrateur |
| `SEED_USER_PASSWORD` | mot de passe du compte de démonstration `user@securehome.local` (pour le jury) |
| `MAIL_SMTP_USER`, `MAIL_FROM` | votre adresse Gmail |
| `MAIL_SMTP_PASSWORD` | votre **mot de passe d'application** Gmail (16 caractères) |

Ne touchez pas aux trois clés générées (`SECRET_KEY`, `DEVICE_HMAC_KEY`, `DATA_ENCRYPTION_KEY`) ;
copiez-les dans un gestionnaire de mots de passe : sans `DATA_ENCRYPTION_KEY`, les données chiffrées sont perdues.

## Étape 8 — Mise en ligne
```bash
sudo bash /opt/securehome/deploy/install.sh securehome-rokia.duckdns.org
```
Le script démarre l'application, configure nginx et le pare-feu, puis **certbot** demande votre e-mail
et l'acceptation des conditions de Let's Encrypt pour délivrer le certificat HTTPS (renouvelé automatiquement).

**Vérification :** ouvrir `https://securehome-rokia.duckdns.org` sur le PC **et** sur un téléphone
(en 4G ou n'importe quel Wi-Fi) : cadenas valide, page de connexion SecureHome.

## Étape 9 — Utilisation au quotidien
| Besoin | Commande (sur le serveur) |
|---|---|
| Voir les journaux en direct | `sudo journalctl -u securehome -f` |
| Redémarrer | `sudo systemctl restart securehome` |
| État | `sudo systemctl status securehome` |
| **Mettre à jour** après un `git push` depuis le PC | `sudo bash /opt/securehome/deploy/install.sh securehome-rokia.duckdns.org` |
| Sauvegarder la base sur le PC (PowerShell) | `scp -i "$HOME\Downloads\securehome-key.pem" ubuntu@IP:/opt/securehome/instance/smarthome.db .` (après `sudo cp … /home/ubuntu/` et `chown`) |

**Arrêter les frais après la soutenance :** *EC2 › Instances › Terminate*, puis *Elastic IPs › Release*
(une Elastic IP non associée est facturée).

---

## Sécurité du déploiement (à présenter au jury)
- **HTTPS** de bout en bout côté visiteur, certificat reconnu, redirection automatique http → https.
- **Surface d'attaque minimale** : seuls 80/443 sont publics ; SSH limité à votre IP et par clé (pas de mot de passe) ;
  l'application n'écoute que sur 127.0.0.1 ; pare-feu AWS + `ufw` sur le serveur.
- **Service non privilégié** : utilisateur système `securehome` sans shell, écriture limitée à `instance/`.
- **Secrets** uniquement dans `/opt/securehome/.env` (droits 600), générés aléatoirement, jamais sur GitHub.
- **Cookies `Secure`**, IP réelle des visiteurs connue via nginx (`TRUST_PROXY`) pour la journalisation et l'anti force brute.
- **Boîte de développement désactivée** (`DEV_OUTBOX=false`).
- Badge « DONNÉES SIMULÉES » conservé : l'ESP32 reste virtuel tant que le matériel n'est pas relié
  (pour un ESP32 réel : Mosquitto sur le même serveur, port 8883 TLS à ouvrir dans le groupe de sécurité).

## En cas de problème
| Symptôme | Cause probable |
|---|---|
| Le site ne répond pas | groupe de sécurité sans 80/443, ou DNS DuckDNS pas encore à jour (`nslookup`) |
| certbot échoue | le nom ne pointe pas encore vers l'Elastic IP, ou port 80 fermé |
| « 502 Bad Gateway » | l'application ne tourne pas : `sudo journalctl -u securehome -n 50` |
| Déconnexion à chaque redémarrage | `SECRET_KEY` vide dans `.env` |
| E-mails non reçus | mot de passe d'application Gmail incorrect (voir les journaux) |
