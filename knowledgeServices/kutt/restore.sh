#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 || ! -f "$1" ]]; then
  echo "Usage: $0 /path/to/kutt-backup.tar.zst.gpg" >&2
  exit 1
fi

for command in docker gpg sqlite3 tar zstd; do
  if ! command -v "$command" >/dev/null; then
    echo "ERROR: Required command not found: $command" >&2
    exit 1
  fi
done

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
backup="$1"
tmp_dir="$(mktemp -d)"
trap 'rm -rf -- "$tmp_dir"; unset PASSPHRASE' EXIT

if [[ -z "${PASSPHRASE:-}" ]]; then
  read -r -s -p "GPG passphrase: " PASSPHRASE
  printf '\n'
fi
if [[ -z "$PASSPHRASE" ]]; then
  echo "ERROR: Passphrase cannot be empty" >&2
  exit 1
fi

echo "Decrypting and validating the backup..."
gpg --batch --yes --pinentry-mode loopback --passphrase-fd 3 -d "$backup" 3<<<"$PASSPHRASE" \
  | zstd -d | tar -xOf - ./data.sqlite > "$tmp_dir/data.sqlite"
if [[ "$(sqlite3 -readonly "$tmp_dir/data.sqlite" 'PRAGMA integrity_check;')" != "ok" ]]; then
  echo "ERROR: SQLite integrity check failed" >&2
  exit 1
fi
if [[ "$(sqlite3 -readonly "$tmp_dir/data.sqlite" \
  "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='knex_migrations';")" != "1" ]]; then
  echo "ERROR: The backup does not contain a Kutt migration table" >&2
  exit 1
fi

running_backup="$(docker ps -q --filter 'name=^/filedata-backup$')"
if [[ -n "$running_backup" ]]; then
  echo "ERROR: Stop filedata-backup before restoring, then restart it afterwards." >&2
  exit 1
fi
read -r -p "Replace the Kutt database with this backup? [y/N] " answer
if [[ "$answer" != y && "$answer" != Y ]]; then
  echo "Restore cancelled."
  exit 1
fi

cd "$script_dir"
docker compose config -q
docker compose down
docker volume inspect kutt_filedata >/dev/null 2>&1 || docker volume create kutt_filedata
tar -cf - -C "$tmp_dir" data.sqlite \
  | docker run --rm -i -v kutt_filedata:/restore alpine:3.24.4 \
    sh -ec 'rm -f /restore/data.sqlite /restore/data.sqlite-wal /restore/data.sqlite-shm /restore/data.sqlite-journal; tar -xf - -C /restore'
docker compose up -d
echo "Restore completed. Check Kutt logs and verify the restored links."
