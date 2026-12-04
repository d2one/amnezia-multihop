# Operating the VPN

## Check tunnel health

Run `./vpnctl check office` from the machine you deploy from. It tests reverse SSH access, compares the exit server's active UDP port with its saved port, and reports the peer endpoint observed by the entry server. NAT can translate the source port, so the observed port can differ from the port inside the exit container. The command also tests ping through the tunnel, checks HTTPS egress from both client subnets, and confirms that the failover timer is active.

To inspect the timer, recent checks, and exit port settings, run these commands on the entry server.

```sh
systemctl list-timers vpn-port-failover.timer
journalctl -u vpn-port-failover.service -n 40 --no-pager
ssh -F /etc/vpn-failover/ssh_config vpn-exit-admin /usr/local/lib/vpn-port-failover/exit.py status
```

## Test UDP port failover

The timer schedules the next check 30 seconds after the previous check finishes. Three consecutive failures trigger a switch to the other UDP port. The exit server sends traffic so the entry server can learn its new endpoint. Once tunnel traffic passes on the new port, the service saves that port on both servers.

If both ports fail, the service restores the previous settings and waits 30 minutes before trying another switch. If a switch is interrupted, the next run uses `/var/lib/vpn-port-failover/state.json` to restore the previous settings.

To test a new site with the default ports, run the first command below on the entry server to switch to the reserve port. Run `./vpnctl check office` on your deployment machine, then run the second command on the entry server to return to the primary port. Traffic may pause briefly during each switch.

```sh
/usr/local/lib/vpn-port-failover/entry.py commission 40126
/usr/local/lib/vpn-port-failover/entry.py commission 40125
```

## Set up Telegram alerts

1. Create a dedicated bot with [BotFather](https://t.me/BotFather).
2. On your deployment machine, save the bot token on a single line in `sites/office/telegram.token` and set the file permissions to `0600`.
3. Generate a one-time pairing code with `openssl rand -hex 12`. In a private chat with your bot, send `/start CODE`, replacing `CODE` with the generated value.
4. From the repository root, run the following command using the same code.

```sh
./vpnctl telegram office CODE
```

The bot sends a test message to the paired chat. The exit server sends alerts when the VPN switches ports automatically or a recovery attempt fails. The entry server keeps each alert in its queue until Telegram confirms delivery, including while the chat is unpaired or the delivery channel is unavailable. A successful manual switch with `commission` prints its result in the terminal.

## Deploy on a new pair of servers

Run `./vpnctl init new-site` and follow the [deployment guide](../README.md#deploy-your-first-site) with the new server addresses. Copy the full list of device names into the site configuration before the first `generate`. Each site gets its own keys. To move a device to the new site, import its new client profile.

## Back up and restore a site

To restore a site with the same addresses and keys, keep a separate encrypted backup of the **entire** `sites/<name>/` directory. If you manually change peers or ports on either server after deployment, include the current server configurations in the backup and check them during recovery.

After cloning the repository, restore the site directory under its original name. If you replaced a server, verify its new SSH host key against the fingerprint from your provider. Run `preflight`, `deploy`, and `check` for the restored site. The installer generates administrative SSH keys on the new servers. Pair Telegram again when restoring to a fresh exit server.

In the original working directory, `local/production/` holds the existing site's instructions, one-off scripts, and history. Its active keys, diagnostics, and snapshots are in `secrets/`, `artifacts/`, and `server-snapshots/`. Git excludes these local directories. Follow the existing site's maintenance instructions when working on it. Use `deploy` for a new site or to resume an installation created by this installer.
