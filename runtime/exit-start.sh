#!/bin/sh
set -eu
iptables -P FORWARD DROP
ip6tables -P FORWARD DROP
for subnet in 10.77.0.0/24 10.79.0.0/24; do
    iptables -A FORWARD -i awgexit -o eth0 -s "$subnet" -j ACCEPT
    iptables -A FORWARD -i eth0 -o awgexit -d "$subnet" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -t nat -A POSTROUTING -s "$subnet" -o eth0 -j MASQUERADE
done
iptables -A INPUT -i awgexit -p icmp -j ACCEPT
iptables -A INPUT -i awgexit -j REJECT
iptables -t mangle -A FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu
amneziawg-go -f awgexit &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; exit 0' TERM INT
attempts=0
until [ -S /var/run/amneziawg/awgexit.sock ]; do
    attempts=$((attempts + 1))
    [ "$attempts" -lt 100 ] || exit 1
    sleep 0.1
done
awg setconf awgexit /config/awgexit.conf
ip address add 10.80.0.1/30 dev awgexit
ip link set dev awgexit mtu 1280 up
ip route add 10.77.0.0/24 dev awgexit
ip route add 10.79.0.0/24 dev awgexit
wait "$pid"
