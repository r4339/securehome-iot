#!/usr/bin/env bash
# =============================================================================
#  Installation / mise à jour de SecureHome sur un serveur Ubuntu 24.04 (AWS EC2)
#
#  Usage (sur le serveur) :  sudo bash install.sh mon-domaine.duckdns.org
#
#  1er lancement : installe tout, crée /opt/securehome/.env avec des clés générées, puis S'ARRÊTE
#                  pour que vous complétiez .env (Gmail, compte administrateur).
#  2e lancement  : démarre l'application, configure nginx, le pare-feu et le HTTPS (Let's Encrypt).
#  Lancements suivants : met à jour le code depuis GitHub et redémarre.
# =============================================================================
set -euo pipefail

DOMAIN="${1:?Usage : sudo bash install.sh mon-domaine.duckdns.org}"
APP_DIR=/opt/securehome
REPO=https://github.com/r4339/securehome-iot.git
[ "$(id -u)" -eq 0 ] || { echo "Lancer avec sudo."; exit 1; }

echo "==> Paquets système"
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip git nginx certbot python3-certbot-nginx ufw > /dev/null

echo "==> Utilisateur système dédié (sans connexion possible)"
id securehome &>/dev/null || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin securehome

echo "==> Code depuis GitHub"
if [ -d "$APP_DIR/.git" ]; then
  git config --global --add safe.directory "$APP_DIR"
  git -C "$APP_DIR" pull --ff-only
else
  git clone -q "$REPO" "$APP_DIR"
fi

echo "==> Environnement Python"
[ -d "$APP_DIR/.venv" ] || python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
mkdir -p "$APP_DIR/instance"

if [ ! -f "$APP_DIR/.env" ]; then
  echo "==> Création de $APP_DIR/.env avec des clés générées"
  cp "$APP_DIR/deploy/env.production.example" "$APP_DIR/.env"
  PY="$APP_DIR/.venv/bin/python"
  SK=$($PY -c "import secrets; print(secrets.token_hex(32))")
  HK=$($PY -c "import secrets; print(secrets.token_hex(32))")
  FK=$($PY -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
  sed -i "0,/__A_GENERER__/s//$SK/" "$APP_DIR/.env"
  sed -i "0,/__A_GENERER__/s//$HK/" "$APP_DIR/.env"
  sed -i "0,/__A_GENERER__/s//$FK/" "$APP_DIR/.env"
  sed -i "s/__DOMAINE__/$DOMAIN/g" "$APP_DIR/.env"
  chown -R securehome:securehome "$APP_DIR"
  chmod 600 "$APP_DIR/.env"
  echo
  echo "  >>> Complétez maintenant : sudo nano $APP_DIR/.env"
  echo "      (SEED_ADMIN_*, mots de passe, MAIL_SMTP_PASSWORD Gmail…)"
  echo "  >>> Puis relancez :         sudo bash $APP_DIR/deploy/install.sh $DOMAIN"
  exit 0
fi

chown -R securehome:securehome "$APP_DIR"
chmod 600 "$APP_DIR/.env"

echo "==> Service systemd"
cp "$APP_DIR/deploy/securehome.service" /etc/systemd/system/securehome.service
systemctl daemon-reload
systemctl enable -q securehome
systemctl restart securehome

echo "==> nginx"
sed "s/__DOMAINE__/$DOMAIN/g" "$APP_DIR/deploy/nginx-securehome.conf" > /etc/nginx/sites-available/securehome
ln -sf /etc/nginx/sites-available/securehome /etc/nginx/sites-enabled/securehome
rm -f /etc/nginx/sites-enabled/default
nginx -t -q
systemctl reload nginx

echo "==> Pare-feu (SSH + web uniquement)"
ufw allow OpenSSH > /dev/null
ufw allow 'Nginx Full' > /dev/null
ufw --force enable > /dev/null

echo "==> Certificat HTTPS Let's Encrypt"
if [ ! -d "/etc/letsencrypt/live/$DOMAIN" ]; then
  # Questions interactives : adresse e-mail et acceptation des conditions de Let's Encrypt
  certbot --nginx -d "$DOMAIN" --redirect
else
  certbot renew -q || true
fi

sleep 2
systemctl --no-pager --lines=5 status securehome || true
echo
echo "  SecureHome est en ligne : https://$DOMAIN"
