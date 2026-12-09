# Gluetun – ProtonVPN WireGuard

VPN client container providing a ProtonVPN free-tier WireGuard tunnel for the `security_network`. Other containers can route all their traffic through this container using Docker's `network_mode: "service:gluetun"`. Gluetun also provides an HTTP proxy on `gluetun:8888` for services that need proxied HTTP(S) egress while remaining on their own category network.

---

## Required `.env` Variables

Add these to `securityServices/gluetun/.env` (never commit this file):

| Variable | Description | Where to get it |
|---|---|---|
| `WIREGUARD_PRIVATE_KEY` | Your WireGuard private key | ProtonVPN dashboard → Downloads → WireGuard configuration → export `.conf` → `PrivateKey` field |
| `WIREGUARD_ADDRESSES` | Comma-separated IPv4 and IPv6 WireGuard interface addresses | Same `.conf` file → `Address` field |
| `SERVER_COUNTRIES` | Comma-separated free-tier country names | ProtonVPN free servers are available in `Japan`, `Netherlands`, `USA` |

> **Note**: `FREE_ONLY=on` is set in `docker-compose.yml` to ensure only ProtonVPN free-tier servers are selected.

---

## Enable IPv6

The NPM Compose stack creates `security_network` with IPv6 enabled and an
explicit ULA subnet, including on Docker Engine versions that do not allocate
IPv6 subnets automatically. Other category networks do not need IPv6 for
Gluetun's HTTP proxy. ProtonVPN must provide an IPv6 address and the selected
server must support IPv6; download a current WireGuard configuration if needed.
Copy both addresses from its `Address` field to `WIREGUARD_ADDRESSES` in
Gluetun's local `.env`, preserving the IPv4 address. Do not share the
configuration file or private key.

An existing Docker network cannot be updated in place. Schedule downtime and:

1. Before removing anything, check that the ULA subnet in
   `securityServices/npm/docker-compose.yml` does not overlap other Docker
   networks or host, LAN, or VPN routes. Inspect Docker subnets with
   `docker network inspect $(docker network ls -q)` and host IPv6 routes with
   `ip -6 route show table all`. If there is a conflict, choose a different
   unique ULA `/64` in the NPM Compose file. An existing IPv6-enabled
   `security_network` also needs recreation if its subnet differs from the
   configured subnet.
2. List attached containers with `docker network inspect security_network` and
   note the Compose stacks needed to recreate them. Enabling IPv6 affects all
   containers on the network; review host firewall rules and each service's
   IPv6 exposure and direct egress before proceeding.
3. Stop and remove the attached containers using their respective Compose
   stacks, without removing their volumes. For NPM, use
   `docker compose -f securityServices/npm/docker-compose.yml rm -sf npm`
   rather than `down`, so its other networks are not removed.
4. Remove the now-unused network with `docker network rm security_network`.
   Start NPM with `docker compose -f securityServices/npm/docker-compose.yml up -d`
   to create the updated network, then recreate Gluetun and the other affected
   stacks. Recreate containers through Compose to restore network aliases and
   their configured connections.
5. Confirm `docker network inspect --format '{{.EnableIPv6}}' security_network`
   prints `true`. Check the Gluetun logs and test IPv6 through its network stack:

   ```bash
   docker run --rm --network container:gluetun curlimages/curl:latest -6 -fsS https://api64.ipify.org
   ```

   Confirm the returned IPv6 address belongs to ProtonVPN, not your ISP. If
   the test fails or reveals your ISP address, do not rely on IPv6 until the
   tunnel and firewall have been investigated. Test the affected indexer
   separately: an HTTP proxy 503 does not necessarily indicate an IPv6 problem.

See the [Gluetun IPv6 setup guide](https://github.com/qdm12/gluetun-wiki/blob/main/setup/advanced/ipv6.md)
and [ProtonVPN's WireGuard guide](https://protonvpn.com/support/wireguard-linux).

---

## Troubleshoot Sonarr Indexer Proxy Errors

A proxy CONNECT 503 can have causes other than IPv6. Check the VPN and proxy
independently of the indexer:

```bash
docker exec sonarr curl --fail --silent --show-error --output /dev/null \
  --noproxy '' --proxy http://gluetun:8888 https://ipv6.icanhazip.com/
docker exec sonarr curl --silent --show-error --output /dev/null \
  --write-out 'Jackett HTTP status: %{http_code}\n' --noproxy '*' http://jackett:9117/
```

The first request tests an IPv6-only destination through the proxy; the second
tests Jackett directly and can return a redirect. If these succeed but the
indexer still fails, check the indexer URL configured in Sonarr and the
corresponding Jackett and Gluetun logs. Avoid sharing API keys or full indexer
URLs. Do not bypass the VPN proxy for external indexers as a troubleshooting
shortcut.

---

## Start / Stop / Restart

```bash
# Start
docker compose -f securityServices/gluetun/docker-compose.yml up -d

# Stop
docker compose -f securityServices/gluetun/docker-compose.yml down

# Restart
docker compose -f securityServices/gluetun/docker-compose.yml restart

# Recreate (after config change)
docker compose -f securityServices/gluetun/docker-compose.yml up -d --force-recreate

# View logs
docker compose -f securityServices/gluetun/docker-compose.yml logs -f
```

---

## Verify Tunnel Health

Check that traffic exits through a ProtonVPN IP:

```bash
docker exec gluetun wget -qO- https://ifconfig.me/ip
```

Expected: a ProtonVPN IP address (not your home IP). The Gluetun logs also show
the public IP on startup. The address below is a documentation-only example:

```
INFO [ip getter] Public IP address is 203.0.113.10 (example location ...)
```

---

## Attaching Another Container via VPN

To route a container's traffic through the VPN, add it to the same `docker-compose.yml` and set:

```yaml
services:
  my-service:
    image: ...
    network_mode: "service:gluetun"
    depends_on:
      - gluetun
```

The service will share Gluetun's network stack and all its traffic will exit through the VPN.

---

## Internal HTTP Proxy

The HTTP proxy is enabled with `HTTPPROXY=on` and is reachable at `http://gluetun:8888` from containers on `security_network`. Keep the host port mapping commented out; the proxy is intentionally internal.

```yaml
    environment:
      http_proxy: http://gluetun:8888
      https_proxy: http://gluetun:8888
      no_proxy: localhost,127.0.0.1
    networks:
      - default
      - security_network
```

Proxy consumers retain their category network and join `security_network` to reach the proxy. `no_proxy` lists internal destinations that must bypass it.

---

## Rotating WireGuard Credentials

ProtonVPN WireGuard keys do not expire automatically but should be rotated periodically:

1. Go to ProtonVPN dashboard → Downloads → WireGuard configuration
2. Delete the old key and generate a new one
3. Update `WIREGUARD_PRIVATE_KEY` and `WIREGUARD_ADDRESSES` in `securityServices/.env`
4. Recreate the container: `docker compose -f securityServices/gluetun/docker-compose.yml up -d --force-recreate`

---

## Rollback

```bash
# Stop and remove the container (no data loss – Gluetun is stateless)
docker compose -f securityServices/gluetun/docker-compose.yml down

# Remove credentials from securityServices/.env if desired
```
