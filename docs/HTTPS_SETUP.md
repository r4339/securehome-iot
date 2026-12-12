\# Configuration HTTPS locale — SecureHome



\## 1. Création du dossier des certificats



Depuis la racine du projet :



```cmd

mkdir instance\\certs

cd instance\\certs

```



\## 2. Génération du certificat HTTPS



Remplacer `IP\_DU\_PC` par l'adresse IPv4 Wi-Fi obtenue avec `ipconfig`.



```cmd

"C:\\Program Files\\Git\\usr\\bin\\openssl.exe" req -x509 -nodes -newkey rsa:2048 -keyout key.pem -out cert.pem -days 365 -subj "/CN=SecureHome" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:IP\_DU\_PC"

```



Deux fichiers sont générés :

\- `cert.pem` : certificat HTTPS.

\- `key.pem` : clé privée du serveur.



\## 3. Configuration du fichier .env



```ini

SSL\_CERT\_FILE=instance/certs/cert.pem

SSL\_KEY\_FILE=instance/certs/key.pem

SESSION\_COOKIE\_SECURE=true

HOST=0.0.0.0

APP\_LAN\_URL=auto

APP\_BASE\_URL=https://127.0.0.1:5000

```



\## 4. Lancement de la plateforme



Depuis la racine du projet :



```cmd

.venv\\Scripts\\activate

python run.py

```



\## 5. Accès à la plateforme



\- Depuis le PC : https://127.0.0.1:5000

\- Depuis un téléphone connecté au même réseau : https://IP\_DU\_PC:5000



Le pare-feu doit autoriser le port TCP 5000 pour les connexions depuis le réseau local.



\## 6. Sécurité



Le certificat étant autosigné, le navigateur peut afficher un avertissement tant qu'il ne lui fait pas confiance.



Ne jamais publier sur GitHub :

\- Le fichier `.env`.

\- La clé privée `key.pem`.

\- Les mots de passe et clés HMAC.



Cette configuration est destinée à un environnement local de démonstration et non à la production.

