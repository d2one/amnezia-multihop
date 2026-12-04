#!/bin/sh
# Runs from a private, per-invocation SSH upload directory. New installations only.
set -eu
umask 077
role=$1
. ./site.env
root=/opt/amnezia-multihop-v3
lib=/usr/local/lib/vpn-port-failover
container=amnezia-multihop-v3-$role
id=$(cat install-id)
exec 9>/run/lock/amnezia-multihop-install
flock -x 9

if [ -d "$root" ]; then
    cmp -s "$root/.installation" install-id || { echo "Existing VPN belongs to another installation" >&2; exit 1; }
else
    # A complete ownership marker is present as soon as the directory becomes visible.
    tmp=$(mktemp -d /opt/.vpn-install.XXXXXXXX)
    install -m 600 install-id "$tmp/.installation"
    mv -T "$tmp" "$root"
fi
mkdir -p "$lib"
chmod 700 "$lib"
install -m 600 port_config.py site.json "$lib/"
install -m 700 "$role.py" "$lib/"
for conf in ./*.conf; do
    # A repeated deploy preserves live port selection and existing peer identities.
    if [ ! -e "$root/${conf#./}" ]; then
        install -m 600 "$conf" "$root/.incoming"
        mv "$root/.incoming" "$root/${conf#./}"
    fi
done
install -m 600 start.sh "$root/start.sh"
docker build --platform linux/amd64 -q -t amnezia-multihop:3.1 - < Dockerfile
if docker container inspect "$container" >/dev/null 2>&1; then
    owner=$(docker inspect -f '{{index .Config.Labels "org.amnezia.multihop.install"}}' "$container")
    [ "$owner" = "$id" ]
    docker start "$container" >/dev/null
else
    set -- --name "$container" --label "org.amnezia.multihop.install=$id" --restart unless-stopped \
        --cap-add NET_ADMIN --device /dev/net/tun:/dev/net/tun \
        --sysctl net.ipv4.ip_forward=1 --sysctl net.ipv4.conf.all.rp_filter=0 \
        --sysctl net.ipv4.conf.default.rp_filter=0 --sysctl net.ipv6.conf.all.disable_ipv6=0 \
        --sysctl net.ipv6.conf.all.forwarding=0 --volume "$root:/config:ro" \
        --log-opt max-size=5m --log-opt max-file=2 --health-interval 30s \
        --health-timeout 5s --health-start-period 15s --health-retries 3
    if [ "$role" = entry ]; then
        if ! docker network inspect amnezia-v3 >/dev/null 2>&1; then
            docker network create --label "org.amnezia.multihop.install=$id" --subnet 172.30.31.0/28 amnezia-v3
        fi
        [ "$(docker network inspect -f '{{index .Labels "org.amnezia.multihop.install"}}' amnezia-v3)" = "$id" ]
        set -- "$@" --network amnezia-v3 --ip 172.30.31.2 -e "EXIT_IP=$EXIT_IP" -e "LINK_PORT=$LINK_PORT" \
            -p "$ENTRY_IP:$APP_PORT:$APP_PORT/udp" -p "$ENTRY_IP:$ROUTER_PORT:$ROUTER_PORT/udp" \
            -p "$ENTRY_IP:$LINK_PORT:$LINK_PORT/udp" --health-cmd 'ping -c 1 -W 3 10.80.0.1 >/dev/null'
    else
        set -- "$@" --network bridge --health-cmd 'awg show awgexit listen-port >/dev/null'
    fi
    docker run --platform linux/amd64 -d "$@" amnezia-multihop:3.1
fi

if [ "$role" = entry ]; then
    install -m 644 vpn-port-failover.service vpn-port-failover.timer /etc/systemd/system/
    keys=/etc/vpn-failover
else
    install -m 644 vpn-exit-admin-tunnel.service /etc/systemd/system/
    install -d -m 700 /etc/vpn-port-alert
    keys=/etc/vpn-admin-tunnel
fi
install -d -m 700 "$keys"
if [ ! -e "$keys/id_ed25519" ]; then
    ssh-keygen -q -t ed25519 -N '' -f "$keys/id_ed25519"
fi
install -m 600 site.env "$keys/site.env"
systemctl daemon-reload
