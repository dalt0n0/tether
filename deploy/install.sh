#!/usr/bin/env bash
# Tether installer for a Debian 12 / Ubuntu 22.04+ LXC or VM. Run as root from the tether folder:
#   bash deploy/install.sh
# Safe to run again: it keeps an existing .env and database, rebuilds and restarts.
# Non-interactive: TETHER_DOMAIN=tether.example.com ADMIN_ALLOWED_CIDRS="192.168.1.0/24" bash deploy/install.sh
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
  [ ! -t 0 ] || { read -rsp "Hatz API key (input hidden; leave blank to set it later in Settings): " HKEY; echo; }
  [ -n "$HKEY" ] && setval HATZ_API_KEY "$HKEY"
  unset HKEY
fi
chmod 600 .env

# ---- reverse proxy mode -------------------------------------------------------------------------
# TRUSTED_PROXY=<ip> (env or .env) means an existing proxy such as Traefik terminates TLS:
# use docker-compose.external-proxy.yml and let only that IP reach port 8000.
[ -n "${TRUSTED_PROXY:-}" ] && setval TRUSTED_PROXY "$TRUSTED_PROXY"
TRUSTED_PROXY="$(getval TRUSTED_PROXY)"
if [ -n "$TRUSTED_PROXY" ]; then
  setval COMPOSE_FILE docker-compose.external-proxy.yml
  MODE=external
else
  MODE=caddy
fi

# ---- backend TLS (external proxy mode) ------------------------------------------------------
# BACKEND_TLS=1 encrypts the proxy -> Tether hop too: Tether serves HTTPS on 8000 with its own
# certificate, and the proxy trusts exactly that certificate (copy tls/backend.crt to the proxy).
[ -n "${BACKEND_TLS:-}" ] && setval BACKEND_TLS "$BACKEND_TLS"
mkdir -p tls
if [ "$MODE" = external ] && [ "$(getval BACKEND_TLS)" = 1 ]; then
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

# ---- sanity checks ------------------------------------------------------------------------
DOMAIN="$(getval TETHER_DOMAIN)"; PUB="$(getval PUBLIC_URL)"
[ -n "$(getval SECRET_KEY)" ] || die "SECRET_KEY is empty in .env."
[[ "$PUB" == https://* ]] || die "PUBLIC_URL must start with https:// (it is '$PUB')."
[ "$PUB" = "https://$DOMAIN" ] || warn "PUBLIC_URL ($PUB) does not match TETHER_DOMAIN ($DOMAIN)."
[ -n "$(getval ADMIN_ALLOWED_CIDRS)" ] || warn "ADMIN_ALLOWED_CIDRS is empty: the web UI would be open to the internet."
[ -n "$(getval HATZ_API_KEY)" ] || warn "No HATZ_API_KEY yet. Add it under Settings after signing in."
RESOLVED="$(getent ahostsv4 "$DOMAIN" | awk '{print $1; exit}' || true)"
if [ -z "$RESOLVED" ]; then warn "$DOMAIN does not resolve yet. Let's Encrypt will fail until it points at your WAN IP."
else say "$DOMAIN resolves to $RESOLVED"; fi

# ---- build, validate, start -----------------------------------------------------------------
if [ "$MODE" = caddy ]; then
  say "Validating the Caddy configuration"
  docker compose run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null \
    || die "Caddyfile is invalid (see above)."
else
  say "External proxy mode: port 8000 will only accept connections from $TRUSTED_PROXY"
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
fi
say "Building and starting (first build takes a few minutes)"
docker compose up -d --build
[ "$MODE" = external ] && systemctl restart tether-firewall.service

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
echo "   Web UI (from an allowed network):  $PUB   (LAN: https://$LANIP needs split DNS or hairpin NAT; use the name)"
if [ "$MODE" = caddy ]; then echo "   Port-forward TCP 443 and TCP 80 on your router to $LANIP"
elif [ -n "$(getval TLS_CERT_FILE)" ]; then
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
