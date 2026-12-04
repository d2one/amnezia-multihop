# Two-hop VPN with AmneziaWG

Devices connect to the entry server, which forwards their traffic through a separate AmneziaWG 3.1 tunnel to the exit server. The exit server performs NAT, so websites see its public IPv4 address. Each device gets its own key and profile. Apps use AWG 3.1, and compatible routers use AWG 2.0.

| Path | Purpose |
|---|---|
| `vpnctl` | Prepare, deploy, and verify a VPN installation |
| `config/site.example.json` | Site template with both servers, five UDP ports, and the device list |
| `tools/` | Generate keys, package deployment files, and transfer them over SSH |
| `runtime/` | Pinned Docker image and container networking rules |
| `ops/admin/` and `ops/failover/` | Reverse SSH tunnel, UDP port failover, systemd units, and Telegram alerts |
| `sites/<name>/` | Local settings, generated keys, and device profiles for one installation |

## Prepare the servers

Use two separate **x86-64** Linux servers with systemd, OpenSSH, and distinct static IPv4 addresses. These instructions target Debian and Ubuntu. Each server needs Docker Engine, Python 3.9 or later, a `/dev/net/tun` device, and SSH key access as root. On a fresh Debian installation, run the following commands on both servers.

```sh
apt-get update
apt-get install -y docker.io openssh-server python3 iproute2 util-linux ca-certificates
systemctl enable --now docker ssh
modprobe tun
test -c /dev/net/tun
```

Configure your provider's firewall for the following traffic. If you change ports in the site JSON, update the corresponding firewall rules.

| Traffic | Default rule |
|---|---|
| Devices → entry | Allow inbound UDP on ports 443 and 8443. |
| Exit → entry VPN tunnel | Allow UDP from the exit server's IP to port 1234 on the entry server, including return traffic. The exit uses source port 40125 or 40126. If Docker or an upstream NAT translates the source port, the rule must also accept the translated port. |
| Exit → entry administrative tunnel | Allow TCP to port 22 on the entry server. This connection provides administrative access independently of the VPN. Its listener on the entry server binds to `127.0.0.1:22068`. |

Each server's `ip` value must be assigned to one of its network interfaces and be reachable from the other server. By default, the egress check expects the exit server's configured IP. If your provider uses upstream NAT, set the top-level `egress_ip` field to the public address that websites will see. Reserve `10.77.0.0/24`, `10.79.0.0/24`, `10.80.0.0/30`, and `172.30.31.0/28` for the deployment. Check that they do not overlap with your existing networks.

On the Mac or Linux machine you deploy from, install Python 3.9 or later, OpenSSH, and OpenSSL with X25519 support. Verify each server's SSH host key against the fingerprint from your provider and confirm you can log in to both servers without a password. The `ssh` field accepts `root@host` or an alias from `~/.ssh/config`. An alias can specify a custom port, identity file, or jump host. The reverse administrative tunnel uses TCP port 22 on both servers.

## Deploy your first site

Run these commands from the repository root. This example creates a site named `office`.

```sh
./vpnctl init office
# Edit sites/office/site.json and set both server IPs, SSH targets, and device names.
./vpnctl plan office
./vpnctl generate office
./vpnctl preflight office
./vpnctl deploy office
./vpnctl check office
```

`init` copies the template with example addresses. Both `plan` and `generate` run offline. Running `generate` again preserves the site's existing keys. Use `preflight` to check SSH access and system dependencies before installation.

`deploy` builds the image, starts the containers, configures reverse SSH, verifies internet access, and enables the failover timer. If deployment is interrupted, rerun `./vpnctl deploy office` with the same site directory. The installer checks the installation ID and preserves the active UDP port.

After `check` succeeds, import each device's profile from `sites/office/private/clients/`. Open `https://1.1.1.1/cdn-cgi/trace` on a connected device and confirm that the `ip=` line shows the exit server's public address. On a router using an IPv4 profile, assign the VPN to the intended devices and configure their IPv6 policy separately. The tunnel between the servers carries IPv4 traffic.

[Operations, Telegram alerts, and migration to another pair of servers (in Russian)](docs/operations.md)
