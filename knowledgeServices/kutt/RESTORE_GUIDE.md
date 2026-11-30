# Kutt Restore Guide

## Prerequisites

- Docker, Docker Compose, GPG, `zstd`, `tar`, and the `sqlite3` CLI on the host.
- An encrypted Kutt archive downloaded from `dropbox:/App_acc/kutt`, the GPG
  passphrase, the service `.env` containing the original JWT secret, and
  `knowledge_network`.
- Schedule downtime. Stop the shared `filedata-backup` container during the
  restore; do not run concurrent backups or restores. Remember whether the
  backup container was running so it can be restarted afterward.

## Restore Steps

### 1. Navigate to Kutt and pause backups

```bash
cd knowledgeServices/kutt
docker stop filedata-backup  # Only if it was running.
```

### 2. Restore the database

```bash
./restore.sh /path/to/kutt_YYYY-MM-DD_HH-MM-SS.tar.zst.gpg
```

The script prompts for the passphrase and confirmation. It decrypts and checks
the SQLite snapshot before stopping Kutt, creates the volume if needed, replaces
the existing database and SQLite journal files, and starts Kutt. Existing data
is overwritten. If restoration fails after Kutt stops, investigate before
starting it again. The script refuses to run while `filedata-backup` is running.

### 3. Resume backups and clear shell state

```bash
docker start filedata-backup  # Only if it was running before the restore.
unset PASSPHRASE
```

## Verification

```bash
docker compose ps
docker compose logs --tail 100 kutt
```

Log in through NPM and verify that an existing short link redirects correctly.
Check the backup cron log after the next run.

## Troubleshooting

- Check the archive, GPG passphrase and SQLite integrity if validation fails.
- Check `.env`, the JWT secret, network, and `docker compose logs kutt`
  if startup fails. Keep Kutt stopped until the database is verified.
- If restoration fails, restart `filedata-backup` only after the Kutt volume
  is in a consistent state. Never run backup and restore concurrently.

## Manual fallback

Only use a trusted Kutt snapshot archive. With `filedata-backup` stopped and
the archive already validated, run in Bash:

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
