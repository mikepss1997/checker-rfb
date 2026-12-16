#!/bin/bash
set -e
cd /opt
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3.12 python3.12-venv git curl libgtk-3-0 libdbus-glib-1-2 libxt6 libx11-xcb1 libxss1 xdg-utils wget fonts-liberation >/dev/null
if [ ! -d checker-restituicao ]; then git clone https://github.com/mikepss1997/checker-restituicao.git; fi
cd checker-restituicao && git pull --ff-only 2>/dev/null || true
python3 -m venv .venv
./.venv/bin/pip install -q -r requirements.txt
./.venv/bin/python -m camoufox fetch >/dev/null 2>&1 || true
sed -e 's|__PLACEHOLDER__|'"'"'""'"'"'|' deploy/checker-head.service > /etc/systemd/system/checker.service
env | grep -E '^(GEMINI_API_KEY|BDCOMP_API_KEY|TWOCAPTCHA_API_KEY|MONGO_URI|MONGO_DB|ADMIN_USER|ADMIN_SENHA)=' | while IFS='=' read -r k v; do
  sed -i "s|^Environment=$k=.*|Environment=$k=$v|" /etc/systemd/system/checker.service
done
systemctl daemon-reload
systemctl enable --now checker
echo HEAD-NO-AR
