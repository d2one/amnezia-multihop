#!/bin/sh
set -eu
iptables -P FORWARD DROP
ip6tables -P FORWARD DROP
iptables -A INPUT -i eth0 -p udp --dport "$LINK_PORT" ! -s "$EXIT_IP" -j DROP
for pair in 'awgin 10.77.0.0/24' 'awgapp 10.79.0.0/24'; do
    set -- $pair
    iface=$1
    subnet=$2
    iptables -A FORWARD -i "$iface" -o awglink -s "$subnet" -j ACCEPT
    iptables -A FORWARD -i awglink -o "$iface" -d "$subnet" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -A INPUT -i "$iface" -j REJECT
    ip6tables -A INPUT -i "$iface" -j REJECT
    iptables -A OUTPUT -s "$subnet" ! -o awglink -j REJECT
    ip rule add priority 100 from "$subnet" table 100
done
iptables -t mangle -A FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu
ip route add unreachable default metric 32760 table 100
pids=''
trap 'kill $pids 2>/dev/null || true; exit 0' TERM INT
rm -f /var/run/amneziawg/*.sock
for iface in awgin awgapp awglink; do
    amneziawg-go -f "$iface" &
    pids="$pids $!"
    attempts=0
    until [ -S "/var/run/amneziawg/$iface.sock" ]; do
        attempts=$((attempts + 1))
        [ "$attempts" -lt 100 ] || exit 1
        sleep 0.1
    done
    awg setconf "$iface" "/config/$iface.conf"
    ip link set dev "$iface" mtu 1220 up
done
ip address add 10.77.0.1/24 dev awgin
ip address add 10.79.0.1/24 dev awgapp
ip address add 10.80.0.2/30 dev awglink
ip route add default dev awglink metric 10 table 100
while true; do
    for pid in $pids; do kill -0 "$pid" || exit 1; done
    sleep 5 & wait $!
done
