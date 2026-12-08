# Jackett Service Documentation

## Overview

Jackett provides torrent indexer search to Sonarr and Radarr. It runs as an
independent Compose stack on `media_network` and `security_network`; its web
interface is not published on a host port. Use Nginx Proxy Manager to route to
`jackett:9117` on `media_network`. The same stack runs FlareSolverr for supported
indexers that encounter browser challenges. Its API is not published on a host
port.

## Persistent Data

| Data | Mount | Backup |
|------|-------|--------|
| Jackett configuration | `jackett_filedata:/config` | Encrypted filedata archive |
| Downloads | `${HOME}/.media/.downloads:/downloads` | Not included |

The previous tracked bind-mounted Jackett configuration was removed and is not
imported. A new volume starts with fresh configuration. Configure indexers and
reconnect Sonarr and Radarr after deployment, or restore an existing encrypted
archive.

FlareSolverr has no persistent configuration or backup volume in this stack.

## First Deployment

The external networks and Gluetun HTTP proxy must already be available.

```bash
cd mediaServices/jackett
docker volume create jackett_filedata
docker compose up -d
```

In the Jackett dashboard, set **FlareSolverr API URL** to
`http://flaresolverr:8191`. Set the Jackett proxy type to `HTTP`, proxy URL
to `gluetun`, and proxy port to `8888`, then apply the server settings. Both
settings are stored in Jackett's configuration volume; starting the containers
alone does not set them.

Test an affected indexer and check the Jackett and FlareSolverr logs to confirm
that Jackett can reach the FlareSolverr API and the indexer returns results.
Verify that both services use the intended VPN exit IP for indexer traffic.

## Operations

```bash
docker compose ps
docker compose logs -f jackett
docker compose logs -f flaresolverr
docker compose down
```

Configure Sonarr and Radarr to use `http://jackett:9117`. Jackett's indexer
client uses the proxy configured in its dashboard; the Compose proxy environment
variables alone do not configure that client. The `no_proxy` environment
variable excludes the FlareSolverr API from the environment-configured proxy.
FlareSolverr's `PROXY_URL` directs its browser requests through Gluetun, although
a proxy supplied in an individual request overrides that setting. Configure
Jackett's proxy as above so both use the same exit. These proxy settings are
not a network-level VPN kill switch; they do not guarantee that all traffic is
tunneled. FlareSolverr cannot solve every challenge or CAPTCHA.

If an indexer still fails, check both containers' logs, confirm Gluetun is
available, and verify the FlareSolverr URL and proxy routing. The service uses
a browser, so concurrent requests can consume significant memory.

## Backup and Restore

The default and Local filedata profiles archive only `jackett_filedata` daily
at 04:30, with seven-day retention. Production archives use
`/Apps/jackett`; acceptance archives use `/App_acc/jackett`. Downloads are not
included.

Use [RESTORE_GUIDE.md](RESTORE_GUIDE.md) and run `./restore.sh` from this
directory to restore the latest archive.