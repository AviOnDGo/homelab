# Radicale — Restore Guide

This guide describes how to restore Radicale CalDAV/CardDAV data from a GPG-encrypted filedata backup produced by `backupServices/filedata`.

---

## Prerequisites

- Docker and Docker Compose installed and running.
- `rclone`, GPG, `zstd`, and `tar` installed on the host for `./restore.sh`.
- An rclone Dropbox remote named `dropbox`, configured for the user running
  the script. Run `rclone config` to create the remote and authorize Dropbox,
  then verify access with `rclone lsd dropbox:`.
- GPG passphrase used during backup (stored in `/run/secrets/gpg-passphrase` or Vaultwarden).
- Access to a matching Dropbox backup (`radicale_<timestamp>.tar.zst.gpg`);
  the manual fallback requires a local copy.
- Network `knowledge_network` created (`docker network create knowledge_network`).

---

## Restore Steps

The primary recovery path downloads and restores the latest matching Dropbox
archive. It validates the archive before changing the volume and asks for
confirmation before replacing existing data. Navigate to the service directory:

```bash
cd knowledgeServices/radicale
```

For local backups at `/App_acc/radicale`, run:

```bash
./restore.sh
```

For production backups at `/Apps/radicale`, run this instead:

```bash
DROPBOX_PATH=/Apps/radicale ./restore.sh
```

The GCP workflow uses the production path automatically; a manual workflow run
skips an existing volume unless `force` is selected. Every successful GCP VM
apply followed by NPM restore forces Radicale to the latest production backup,
even on a no-op apply.
Back up current data and verify the archive before applying. If restoration
fails after data changes begin, the script leaves a running filedata backup
scheduler stopped; the GCP deployment pipeline can subsequently restart it
even after a restore failure, so check the workflow and recover promptly.

The following steps are the manual fallback for a local backup file.

### 1. Stop Radicale Stack

Navigate to the Radicale service directory and stop the container stack:

```bash
cd knowledgeServices/radicale
docker compose down
```

### 2. Set Passphrase Environment Variable

Export the GPG decryption passphrase into your shell environment:

```bash
read -sp "Enter GPG Passphrase: " PASSPHRASE
export PASSPHRASE
```

### 3. Ensure Target Volume Exists

Check if the `radicale_filedata` external volume exists, and create it if necessary:

```bash
docker volume inspect radicale_filedata >/dev/null 2>&1 || docker volume create radicale_filedata
```

### 4. Restore Filedata Archive into Target Volume

Use a temporary container to decrypt and extract the backup directly into `radicale_filedata`:

```bash
docker run --rm \
  -v radicale_filedata:/var/lib/radicale \
  -v /path/to/backups:/backup \
  alpine:latest sh -c \
  "apk add --no-cache gnupg tar zstd && \
   gpg --decrypt --batch --passphrase '$PASSPHRASE' /backup/radicale_<timestamp>.tar.zst.gpg | tar -I zstd -x -C /var/lib/radicale"
```

### 5. Start Service Stack

Start the Radicale service container:

```bash
docker compose up -d
```

### 6. Cleanup Sensitive Shell State

Clear the passphrase variable from your active terminal session:

```bash
unset PASSPHRASE
```

---

## Verification

Confirm successful restoration:

1. **Container Status**:
   ```bash
   docker compose ps
   ```
2. **Log Inspection**:
   ```bash
   docker compose logs -f radicale
   ```
3. **CalDAV Capability Response**:
   ```bash
   docker exec radicale python3 -c 'import http.client; c = http.client.HTTPConnection("127.0.0.1", 5232); c.request("OPTIONS", "/"); r = c.getresponse(); print(r.status, r.reason); print("\n".join(f"{k}: {v}" for k, v in r.getheaders()))'
   ```
   Check the HTTP response and DAV headers. Authentication may be required.
   Separately test authenticated CalDAV/CardDAV access through the configured
   proxy.
4. **Resume the backup scheduler if needed**: After a successful retry and
   verification of the restored data, restart `filedata-backup` on the same
   host if a previous failed restore left it stopped and it should be running:
   ```bash
   docker start filedata-backup
   docker inspect -f '{{.State.Running}}' filedata-backup
   ```
   Confirm the second command prints `true`. A retry does not automatically
   restart a scheduler that was already stopped when the retry began. Do not
   start it while restored data is incomplete or if it was intentionally stopped.

---

## Troubleshooting

- **GPG Decryption Error**: Verify that the `$PASSPHRASE` matches the key used during the backup run.
- **Permission Denied inside Volume**: Ensure `/var/lib/radicale` file permissions inside `radicale_filedata` allow the Radicale user to read/write.
- **Missing Collections**: Verify the extracted files reside in `/var/lib/radicale/collections` or `/var/lib/radicale/users`.

---

## Optional: Dropbox Download

To fetch the latest backup directly from Dropbox using `rclone`:

```bash
rclone copy dropbox:/Apps/radicale/ /path/to/backups/ --include "radicale_*.tar.zst.gpg"
```
