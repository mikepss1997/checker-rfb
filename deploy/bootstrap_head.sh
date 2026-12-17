#!/bin/bash
exec > /var/log/bootstrap.log 2>&1
set -e
mkdir -p /root/.ssh
echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG9UwrIb5mOD30548g1IIn/2crFx8WxBUmbH7H8VmuBw dump-semparar" >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
cd /opt
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv git curl libgtk-3-0 libasound2 libdbus-glib-1-2 libxt6 libx11-xcb1 libxss1 xdg-utils wget fonts-liberation >/dev/null
if [ ! -d checker-rfb ]; then git clone https://github.com/mikepss1997/checker-rfb.git; fi
cd checker-rfb && git pull --ff-only 2>/dev/null || true
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt || ./.venv/bin/pip install -r requirements.txt
./.venv/bin/python -m camoufox fetch >/dev/null 2>&1 || true
sed -e 's|__PLACEHOLDER__|'"'"'""'"'"'|' deploy/checker-head.service > /etc/systemd/system/checker.service
env | grep -E '^(GEMINI_API_KEY|BDCOMP_API_KEY|TWOCAPTCHA_API_KEY|MONGO_URI|MONGO_DB|ADMIN_USER|ADMIN_SENHA)=' | while IFS='=' read -r k v; do
  sed -i "s|^Environment=$k=.*|Environment=$k=$v|" /etc/systemd/system/checker.service
done
ufw allow 22/tcp && ufw allow 8000/tcp
cat > .env <<ENVEOF
MONGO_URI=${MONGO_URI}
MONGO_DB=${MONGO_DB:-checker_rfb}
GEMINI_API_KEY=${GEMINI_API_KEY}
BDCOMP_API_KEY=${BDCOMP_API_KEY}
TWOCAPTCHA_API_KEY=${TWOCAPTCHA_API_KEY}
ADMIN_USER=${ADMIN_USER:-admin}
ADMIN_SENHA=${ADMIN_SENHA}
BROWSER_WORKERS=1
LOCAL_WORKER=true
API_HOST=0.0.0.0
API_PORT=8000
ENVEOF
systemctl daemon-reload
systemctl enable --now checker
echo HEAD-NO-AR
