#!/usr/bin/env bash
# Run on the Proxmox host (as root) to create a Debian 12 container ready for Tether:
#   bash create-lxc.sh <CTID> [storage=local-lvm] [bridge=vmbr0] [ip=dhcp|10.0.0.50/24,gw=10.0.0.1] [vlan tag]
# Unprivileged, with nesting + keyctl (needed for Docker), 2 cores, 4 GB RAM, 16 GB disk, onboot.
set -euo pipefail
CTID="${1:?usage: $0 <CTID> [storage] [bridge] [ip]}"
STORAGE="${2:-local-lvm}"
BRIDGE="${3:-vmbr0}"
IPCFG="${4:-dhcp}"
TAG="${5:-}"
NET="name=eth0,bridge=$BRIDGE,firewall=1"
if [ "$IPCFG" = dhcp ]; then NET="$NET,ip=dhcp"; else NET="$NET,ip=${IPCFG%%,gw=*}"; [[ "$IPCFG" == *gw=* ]] && NET="$NET,gw=${IPCFG##*gw=}"; fi
[ -n "$TAG" ] && NET="$NET,tag=$TAG"

pct status "$CTID" >/dev/null 2>&1 && { echo "CT $CTID already exists"; exit 1; }
pveam update >/dev/null
TEMPLATE="$(pveam available --section system | awk '/debian-12-standard/ {print $2}' | sort -V | tail -1)"
[ -n "$TEMPLATE" ] || { echo "No debian-12 template found"; exit 1; }
pveam list local | grep -q "$TEMPLATE" || pveam download local "$TEMPLATE"

pct create "$CTID" "local:vztmpl/$TEMPLATE" \
  --hostname tether --unprivileged 1 --features nesting=1,keyctl=1 \
  --cores 2 --memory 4096 --swap 1024 --rootfs "$STORAGE:16" \
  --net0 "$NET" --onboot 1 --ostype debian --password "$(openssl rand -base64 18)"
# Proxmox firewall for the container: only 80/443 in. Admin access is via 'pct enter' from the host.
mkdir -p /etc/pve/firewall
cat > "/etc/pve/firewall/$CTID.fw" <<'FW'
[OPTIONS]
enable: 1
policy_in: DROP
policy_out: ACCEPT

[RULES]
IN ACCEPT -p tcp -dport 443 -log nolog
IN ACCEPT -p tcp -dport 80 -log nolog
IN ACCEPT -p icmp -log nolog
FW
pct start "$CTID"
sleep 5
pct exec "$CTID" -- bash -c "apt-get update -qq && apt-get install -y -qq curl ca-certificates >/dev/null"
echo "CT $CTID created. IP: $(pct exec "$CTID" -- hostname -I)"
echo "Next: pct push $CTID tether.tar.gz /root/tether.tar.gz, then in the container: mkdir -p /opt/tether && tar xzf /root/tether.tar.gz -C /opt/tether && bash /opt/tether/deploy/install.sh"
echo "Note: the Proxmox firewall rules only apply if the firewall is enabled at datacenter level."
