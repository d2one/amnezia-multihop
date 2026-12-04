#!/bin/sh
# Public keys were read using the operator's authenticated SSH connections.
set -eu
umask 077
role=$1
. ./site.env
append_key() {
    touch "$2"
    chmod 600 "$2"
    grep -qxF -- "$1" "$2" || printf '\n%s\n' "$1" >> "$2"
}

exec 9>/run/lock/amnezia-multihop-install
flock -x 9
if [ "$role" = entry ]; then
    home=/var/lib/vpn-exit-tunnel
    if ! id vpn-exit-tunnel >/dev/null 2>&1; then
        useradd --system --create-home --home-dir "$home" --shell /usr/sbin/nologin vpn-exit-tunnel
    fi
    [ "$(getent passwd vpn-exit-tunnel | cut -d: -f6)" = "$home" ]
    install -d -m 700 -o vpn-exit-tunnel -g "$(id -gn vpn-exit-tunnel)" "$home/.ssh"
    append_key "restrict,port-forwarding,permitlisten=\"127.0.0.1:22068\" $(cat peer.pub)" "$home/.ssh/authorized_keys"
    chown vpn-exit-tunnel "$home/.ssh/authorized_keys"
    install -m 644 sshd-tunnel.inc /etc/ssh/sshd_config.d/70-vpn-exit-tunnel.conf
    /usr/sbin/sshd -t
    /usr/sbin/sshd -T -C "user=vpn-exit-tunnel,host=localhost,addr=$EXIT_IP" | grep -qx 'allowtcpforwarding remote'
    systemctl reload ssh
    dir=/etc/vpn-failover
    printf 'vpn-exit-peer %s\n' "$(cat host.pub)" > "$dir/known_hosts"
    install -m 600 exit-ssh.inc "$dir/ssh_config"
else
    install -d -m 700 /root/.ssh
    append_key "from=\"127.0.0.1\",restrict $(cat peer.pub)" /root/.ssh/authorized_keys
    printf 'vpn-entry-admin %s\n' "$(cat host.pub)" > /etc/vpn-admin-tunnel/known_hosts
    systemctl enable --now vpn-exit-admin-tunnel.service
fi
