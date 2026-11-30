# Kutt Restore Guide

## Prerequisites

- Docker, Docker Compose, GPG, `zstd`, `tar`, the `sqlite3` CLI, and `rclone`
  configured with the `dropbox` remote. An archive already downloaded can be
  supplied as a path instead of using rclone.
- The GPG passphrase, the service `.env` containing the original JWT secret,
  and `knowledge_network`.
- Schedule downtime. Do not run concurrent backups or restores.

## Restore Steps

### 1. Navigate to Kutt

```bash
cd knowledgeServices/kutt
```

### 2. Restore the database

```bash
DROPBOX_PATH=/App_acc/kutt ./restore.sh
```

The script defaults to `dropbox:/Apps/kutt`; the example selects the local
backup path. It downloads the latest matching archive, prompts for the GPG
passphrase and confirmation, and validates the SQLite snapshot before stopping
Kutt. It pauses `filedata-backup` if running, restores the database, starts
Kutt, and attempts to restart the backup container on success or failure.
Existing Kutt data is overwritten. If restoration or backup restart fails,
check both services and recover incomplete data before relying on backups.

Use `./restore.sh --force` to skip confirmation or `./restore.sh --if-missing`
to skip an existing volume and restore automatically when missing. Both use
the default Dropbox path unless `DROPBOX_PATH` is set. To restore a downloaded
archive instead, run `./restore.sh /path/to/kutt-backup.tar.zst.gpg`.
The original JWT secret must be available to Compose. Concurrent direct
restores and backups are not coordinated by the GCP workflow lock.

### 3. Clear sensitive shell state

```bash
unset PASSPHRASE
```

## Verification

```bash
docker compose ps
docker compose logs --tail 100 kutt
```

Log in through NPM and verify that an existing short link redirects correctly.
Check the backup cron log after the next run.

For GCP, the automated workflow uses `dropbox:/Apps/kutt` instead. It forcibly
restores after every successful Terraform apply and NPM restore; manual runs
skip an existing volume unless forced. See the
[GCP deployment instructions](./SERVICE_DOCUMENTATION.md#gcp-deployment).

## Troubleshooting

- Check the archive, GPG passphrase and SQLite integrity if validation fails.
- Check `.env`, the JWT secret, network, and `docker compose logs kutt`
  if startup fails. Keep Kutt stopped until the database is verified.
- If restoration fails, the script attempts to restart `filedata-backup` if it
  was running. If restart fails, check and restart it manually. An incomplete
  volume can be backed up; recover it promptly.

## Manual fallback

Only use a trusted Kutt snapshot archive. Stop `filedata-backup` first if it
is running, and validate the archive before running the following Bash commands:

```bash
(
set -euo pipefail
cd knowledgeServices/kutt
read -r -s -p "GPG passphrase: " PASSPHRASE; echo
trap 'unset PASSPHRASE' EXIT
docker compose down
docker volume inspect kutt_filedata >/dev/null 2>&1 || docker volume create kutt_filedata
docker run --rm -v kutt_filedata:/restore alpine:3.24.4 \
  sh -ec 'rm -f /restore/data.sqlite /restore/data.sqlite-wal /restore/data.sqlite-shm /restore/data.sqlite-journal'
gpg --batch --yes --pinentry-mode loopback --passphrase-fd 3 -d /path/to/kutt-backup.tar.zst.gpg 3<<<"$PASSPHRASE" \
  | zstd -d | docker run --rm -i -v kutt_filedata:/restore alpine:3.24.4 \
      sh -ec 'tar -xf - -C /restore'
docker compose up -d
)
```

Restart the backup container afterward if it was running.
