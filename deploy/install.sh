#!/usr/bin/env bash
# Tether installer for a Debian 12+ / Ubuntu 22.04+ machine. Run as root from the tether folder:
#   bash deploy/install.sh
# Safe to run again: it keeps an existing .env and database, rebuilds and restarts.
# Tether runs behind your own reverse proxy (Traefik, nginx...), which owns TLS and the public name.
# Non-interactive: TETHER_DOMAIN=tether.example.com TRUSTED_PROXY=10.0.0.2 BACKEND_TLS=1 bash deploy/install.sh
set -euo pipefail
cd "$(dirname "$0")/.."

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root."
. /etc/os-release
case "$ID" in debian|ubuntu) ;; *) die "Only Debian/Ubuntu are supported (found $ID)." ;; esac

# ---- Docker (official repository: Debian's docker.io has no compose v2 plugin) ---------------
if ! docker compose version >/dev/null 2>&1; then
  say "Installing Docker Engine and the compose plugin"
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl gnupg openssl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$ID $VERSION_CODENAME stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
fi
command -v openssl >/dev/null || apt-get install -y -qq openssl

# ---- .env --------------------------------------------------------------------------------
setval() {  # setval KEY VALUE: replace or append; the value is passed through the environment, never parsed
  V="$2" awk -v k="$1" 'BEGIN { v = ENVIRON["V"] } index($0, k "=") == 1 { print k "=" v; done = 1; next } { print } END { if (!done) print k "=" v }' .env > .env.tmp
  cat .env.tmp > .env && rm -f .env.tmp
}
getval() { grep -E "^$1=" .env | head -1 | cut -d= -f2- || true; }

FIRST_PASSWORD=""
if [ ! -f .env ]; then
  say "Creating .env"
  cp .env.example .env
  chmod 600 .env
  setval SECRET_KEY "$(openssl rand -base64 48 | tr -d '\n/+=' | cut -c1-64)"
  FIRST_PASSWORD="$(openssl rand -base64 24 | tr -d '\n/+=' | cut -c1-24)"
  setval ADMIN_PASSWORD "$FIRST_PASSWORD"

  DOMAIN="${TETHER_DOMAIN:-}"
  [ -n "$DOMAIN" ] || read -rp "Public DNS name servers will connect to (e.g. tether.example.com): " DOMAIN
  [ -n "$DOMAIN" ] || die "A domain is required."
  setval TETHER_DOMAIN "$DOMAIN"
  setval PUBLIC_URL "https://$DOMAIN"

  LAN_DEFAULT="$(ip -4 route | awk '/proto kernel/ {print $1; exit}')"
  CIDRS="${ADMIN_ALLOWED_CIDRS:-}"
  [ -n "$CIDRS" ] || [ ! -t 0 ] || read -rp "Networks allowed to open the web UI (space separated CIDRs) [${LAN_DEFAULT}]: " CIDRS
  setval ADMIN_ALLOWED_CIDRS "${CIDRS:-$LAN_DEFAULT}"

  HKEY=""
  [ ! -t 0 ] || { read -rsp "Hatz API key (optional, input hidden; blank = set up a model provider later under Admin > Model providers): " HKEY; echo; }
  [ -n "$HKEY" ] && setval HATZ_API_KEY "$HKEY"
  unset HKEY
fi
chmod 600 .env

# ---- reverse proxy ------------------------------------------------------------------------
# TRUSTED_PROXY: the IP your reverse proxy connects from. Only it may reach port 8000 and set
# X-Forwarded-* headers.
[ -n "${TRUSTED_PROXY:-}" ] && setval TRUSTED_PROXY "$TRUSTED_PROXY"
TRUSTED_PROXY="$(getval TRUSTED_PROXY)"
if [ -z "$TRUSTED_PROXY" ] && [ -t 0 ]; then
  read -rp "IP address of your reverse proxy (e.g. the Traefik host): " TRUSTED_PROXY
  [ -n "$TRUSTED_PROXY" ] && setval TRUSTED_PROXY "$TRUSTED_PROXY"
fi
[ -n "$TRUSTED_PROXY" ] || die "Set TRUSTED_PROXY to your reverse proxy's IP (see README, Reverse proxy)."
sed -i '/^COMPOSE_FILE=/d' .env  # older installs selected docker-compose.external-proxy.yml (now docker-compose.yml)

# ---- backend TLS ---------------------------------------------------------------------------
# BACKEND_TLS=1 encrypts the proxy -> Tether hop too: Tether serves HTTPS on 8000 with its own
# certificate, and the proxy trusts exactly that certificate (copy tls/backend.crt to the proxy).
[ -n "${BACKEND_TLS:-}" ] && setval BACKEND_TLS "$BACKEND_TLS"
mkdir -p tls
if [ "$(getval BACKEND_TLS)" = 1 ]; then
  if [ ! -s tls/backend.crt ] || [ ! -s tls/backend.key ]; then
    CTIP="$(hostname -I | awk '{print $1}')"
    say "Creating the backend TLS certificate for $CTIP"
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 825 -subj "/CN=tether-backend" \
      -addext "subjectAltName=IP:$CTIP,DNS:$(hostname)" -addext "basicConstraints=critical,CA:FALSE" \
      -addext "extendedKeyUsage=serverAuth" -keyout tls/backend.key -out tls/backend.crt 2>/dev/null \
      || die "Could not create the backend certificate."
  fi
  chown 1000:1000 tls/backend.key && chmod 600 tls/backend.key && chmod 644 tls/backend.crt
  setval TLS_CERT_FILE /tls/backend.crt
  setval TLS_KEY_FILE /tls/backend.key
else
  setval TLS_CERT_FILE ""
  setval TLS_KEY_FILE ""
fi

# ---- backups -------------------------------------------------------------------------------
# BACKUP_PATH: a folder on this machine (ideally a mounted share) instead of the Docker volume. The container writes
# there as user 1000. A folder that already exists keeps its owner; we only check it.
[ -n "${BACKUP_PATH:-}" ] && setval BACKUP_PATH "$BACKUP_PATH"
BACKUP_PATH="$(getval BACKUP_PATH)"
if [ -n "$BACKUP_PATH" ]; then
  [[ "$BACKUP_PATH" == /* ]] || die "BACKUP_PATH must be a full path such as /mnt/nas/tether (it is '$BACKUP_PATH')."
  [ -d "$BACKUP_PATH" ] || install -d -m 0700 -o 1000 -g 1000 "$BACKUP_PATH" || die "Could not create $BACKUP_PATH."
  setpriv --reuid 1000 --regid 1000 --clear-groups test -w "$BACKUP_PATH" \
    || warn "User 1000 can't write to $BACKUP_PATH, so backups will fail. Give it access, for example: chown 1000:1000 $BACKUP_PATH"
fi

# ---- sanity checks ------------------------------------------------------------------------
DOMAIN="$(getval TETHER_DOMAIN)"; PUB="$(getval PUBLIC_URL)"
[ -n "$(getval SECRET_KEY)" ] || die "SECRET_KEY is empty in .env."
[[ "$PUB" == https://* ]] || die "PUBLIC_URL must start with https:// (it is '$PUB')."
[ "$PUB" = "https://$DOMAIN" ] || warn "PUBLIC_URL ($PUB) does not match TETHER_DOMAIN ($DOMAIN)."
case " $(getval ADMIN_ALLOWED_CIDRS) " in
  *" 0.0.0.0/0 "*|"  ") warn "The web UI is open to the internet: keep REQUIRE_MFA=true (or use Entra ID sign-in)." ;;
esac
[ "$(getval REQUIRE_MFA)" = true ] || warn "REQUIRE_MFA is not true: accounts can sign in with a password alone."
[ -n "$(getval HATZ_API_KEY)" ] || echo "No Hatz key given: add a model provider under Admin > Model providers after signing in."
RESOLVED="$(getent ahostsv4 "$DOMAIN" | awk '{print $1; exit}' || true)"
if [ -z "$RESOLVED" ]; then warn "$DOMAIN does not resolve yet: point it at your reverse proxy."
else say "$DOMAIN resolves to $RESOLVED"; fi

# ---- firewall, build, start -----------------------------------------------------------------
say "Port 8000 will only accept connections from $TRUSTED_PROXY"
cat > /usr/local/sbin/tether-firewall <<FW
#!/bin/sh
# Allow Tether's published port 8000 only from the reverse proxy ($TRUSTED_PROXY).
iptables -N TETHER 2>/dev/null || iptables -F TETHER
iptables -A TETHER -s $TRUSTED_PROXY -j RETURN
iptables -A TETHER -j DROP
# Match only the client->container direction; replies share the conntrack entry and must pass.
iptables -D DOCKER-USER -p tcp -m conntrack --ctorigdstport 8000 -j TETHER 2>/dev/null || true
iptables -C DOCKER-USER -p tcp -m conntrack --ctdir ORIGINAL --ctorigdstport 8000 -j TETHER 2>/dev/null \
  || iptables -I DOCKER-USER -p tcp -m conntrack --ctdir ORIGINAL --ctorigdstport 8000 -j TETHER
FW
chmod 755 /usr/local/sbin/tether-firewall
cat > /etc/systemd/system/tether-firewall.service <<'UNIT'
[Unit]
Description=Restrict Tether port 8000 to the reverse proxy
After=docker.service
Requires=docker.service
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/tether-firewall
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable tether-firewall.service >/dev/null 2>&1
say "Building and starting (first build takes a few minutes)"
docker compose up -d --build
systemctl restart tether-firewall.service

say "Waiting for Tether to report healthy"
for _ in $(seq 1 60); do
  st="$(docker inspect -f '{{.State.Health.Status}}' tether 2>/dev/null || echo starting)"
  [ "$st" = healthy ] && break
  sleep 2
done
[ "$st" = healthy ] || { docker compose logs --tail 50 tether; die "Tether did not become healthy."; }

LANIP="$(hostname -I | awk '{print $1}')"
echo
say "Tether is running."
echo "   Web UI (through your reverse proxy): $PUB"
if [ -n "$(getval TLS_CERT_FILE)" ]; then
  echo "   Point your proxy at https://$LANIP:8000 and pin $(pwd)/tls/backend.crt (see deploy/traefik-tether.yaml)"
  echo "   Backend certificate SHA-256: $(openssl x509 -in tls/backend.crt -noout -fingerprint -sha256 | cut -d= -f2)"
else echo "   Point your proxy at http://$LANIP:8000 (see deploy/traefik-tether.yaml; BACKEND_TLS=1 encrypts this hop)"; fi
if [ -n "$FIRST_PASSWORD" ]; then
  if [ -t 1 ]; then
    echo "   First sign-in: admin / $FIRST_PASSWORD"
  else
    echo "   First sign-in: admin, password in $(pwd)/.env (ADMIN_PASSWORD)"
  fi
  echo "   After signing in and changing the password, remove ADMIN_PASSWORD from .env."
fi
echo "   Logs: docker compose logs -f     Update: git pull / copy new files, then bash deploy/install.sh"
