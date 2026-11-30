# Kutt

Kutt is a URL shortener running as one container with SQLite and no Redis.
The pinned `kutt/kutt:v3.2.6` image runs migrations at startup. Its database
is stored in the external `kutt_filedata` volume; no host port is published.

## Initial setup

1. Choose a DNS name and point it at Nginx Proxy Manager (NPM). In NPM,
   configure a proxy host for that name with scheme `http`, forward hostname
   `kutt`, and forward port `3000`. Enable an SSL certificate and Force SSL.
   NPM must be connected to the external `knowledge_network`.
2. From this directory, copy `.env.example` to `.env`. Set `KUTT_JWT_SECRET`
   to a long random string. Generate one with:

   ```bash
   openssl rand -hex 32
   ```

   Store the value in `.env`, restrict access to that file, and keep a secure
   backup. Do not commit it. Compose mounts the value as a secret file inside
   the container; Kutt reads it via `JWT_SECRET_FILE`. Preserve the same value
   across restarts and restores; changing it invalidates existing tokens.
   When upgrading from the previous configuration, replace
   `KUTT_JWT_SECRET_FILE` with `KUTT_JWT_SECRET` and use the contents of the
   existing secret file as its value.
3. Create the network if needed and the persistent volume:

   ```bash
   docker network inspect knowledge_network >/dev/null 2>&1 || docker network create knowledge_network
   docker volume inspect kutt_filedata >/dev/null 2>&1 || docker volume create kutt_filedata
   docker compose up -d
   docker compose logs -f kutt
   ```

4. As soon as the HTTPS proxy is reachable, visit
   `https://<your-domain>/create-admin` and create the first administrator
   before exposing the service to untrusted users. Log in, add the NPM
   hostname as a custom domain in Kutt's settings, and select it under
   **Show advanced options** when creating a link. Test the link's redirect.
   The selected domain must point to NPM and have an HTTPS certificate.
5. From `backupServices/filedata`, run `./start-backup.sh local` after creating
   the volume. This rebuilds and recreates the shared backup container.
   Verify `docker exec filedata-backup crontab -l` includes `kutt` and check
   `/var/log/cron_kutt.log` after the first scheduled run.

Kutt trusts proxy headers. Do not expose its port directly to untrusted clients;
ensure NPM and any proxy in front of it are correctly configured and trusted.
Kutt's default domain remains `localhost:3000`; links created without selecting
a custom domain use that address and are not shareable with other devices.
Adding a custom domain in the UI does not change the default domain. Kutt also
generates custom-domain links with `http://` by default, even behind an HTTPS
proxy. To generate `https://` links, add `CUSTOM_DOMAIN_USE_HTTPS: "true"` under
the service's `environment` in `docker-compose.yml` and recreate the container
with `docker compose up -d`. NPM must already serve HTTPS for that domain.

Registration and anonymous links are disabled. Mail is disabled, so email-based
signup and password resets are unavailable. Rate limiting uses process memory
without Redis and resets on restart. HTTPS is required for production login
cookies.

## Operations and backups

```bash
docker compose ps
docker compose logs -f kutt
docker compose down
```

The local backup profile snapshots the live SQLite database using SQLite's
online backup API, then compresses, GPG-encrypts, and uploads it to
`dropbox:/App_acc/kutt` daily at 04:05, retaining backups for seven days.
The `default` and `prod` profiles also include Kutt. If the SQLite
snapshot fails, the backup fails rather than copying the live files.
The JWT secret in `.env` is not included in the database backup: back it up separately.
Custom themes are not persisted by this setup. See [RESTORE_GUIDE.md](./RESTORE_GUIDE.md).

## GCP deployment

The GCP service group restores Kutt after a successful Terraform apply and NPM
restore, then the production filedata scheduler includes `kutt_filedata`.
**Every apply, including a no-op, overwrites the GCP database** with the latest
matching backup in `dropbox:/Apps/kutt`. Changes since that backup are lost.
Schedule downtime and verify the backup before each apply. Backups are
GPG-encrypted SQLite snapshots, scheduled at 04:05 UTC with seven-day retention.
After a failed restore, the scheduler may still start and back up incomplete
data; check and recover promptly.

Before the first apply:

1. Make a fresh local Kutt backup, verify it is restorable, and copy the
   selected `kutt_YYYY-MM-DD_HH-MM-SS.tar.zst.gpg` archive to
   `dropbox:/Apps/kutt`. The workflow requires this production path and does
   not fall back to `/App_acc/kutt`.
2. Set `KUTT_JWT_SECRET` in the GitHub `prod` environment or repository secrets
   to the original single-line JWT secret. Configure the existing Dropbox and
   GPG secrets and allow `gcp-kutt-restore.yml` in the GCP WIF provider
   condition, as described in the [GCP guide](../../googleCloud/README.md).
3. Ensure the restored NPM instance has `knowledge_network`, the proxy host,
   DNS routing and TLS certificate for the GCP hostname. Verify GCP VM
   capacity and network reachability before exposing the service.

The local and GCP databases diverge after the initial copy; backups are not
synchronization. Choose distinct hostnames or deliberately change DNS/proxy
routing, and configure and select the appropriate custom domain in each UI.

After the workflow is on the default branch, a manual dispatch of
`gcp-kutt-restore.yml` skips an existing Kutt volume unless `force` is selected.
The workflow transfers the secret over SSH stdin, validates the backup before
stopping Kutt, pauses and resumes a running backup container, and checks Kutt
responds. It installs `rclone`, `zstd`, and `sqlite3` on the VM if needed.
Manual restores and service scripts outside the workflow concurrency group
must not run concurrently with backups or other restores.
