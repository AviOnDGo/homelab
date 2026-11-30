#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -gt 1 ]]; then
  echo "Usage: $0 [--if-missing|--force|/path/to/backup.tar.zst.gpg]" >&2
  exit 1
fi

mode="${1:-}"
backup=""
case "$mode" in
  ""|--if-missing|--force) ;;
  --*) echo "ERROR: Unknown option: $mode" >&2; exit 1 ;;
  *)
    if [[ ! -f "$mode" ]]; then
      echo "ERROR: Backup file not found: $mode" >&2
      exit 1
    fi
    backup="$(realpath "$mode")"
    mode=""
    ;;
esac

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
dropbox_path="${DROPBOX_PATH:-/Apps/kutt}"
backup_was_running=false
tmp_dir=""
cleanup() {
  local status=$?
  trap - EXIT
  if [[ "$backup_was_running" == true ]] && ! docker start filedata-backup >/dev/null; then
    echo "ERROR: Could not restart filedata-backup." >&2
    status=1
  fi
  if [[ -n "$tmp_dir" ]]; then
    rm -rf -- "$tmp_dir"
  fi
  unset PASSPHRASE
  exit "$status"
}
trap cleanup EXIT

for command in docker gpg sqlite3 tar zstd; do
  if ! command -v "$command" >/dev/null; then
    echo "ERROR: Required command not found: $command" >&2
    exit 1
  fi
done
if [[ -z "$backup" ]] && ! command -v rclone >/dev/null; then
  echo "ERROR: Required command not found: rclone" >&2
  exit 1
fi
docker info >/dev/null
if [[ "$mode" == --if-missing ]] && docker volume inspect kutt_filedata >/dev/null 2>&1; then
  echo "Kutt volume already exists; skipping restore."
  exit 0
fi
if [[ "$mode" == --if-missing ]] &&
   [[ -n "$(docker ps -a -q --filter 'name=^/kutt$')" ]]; then
  echo "ERROR: Kutt container exists without its volume; refusing restore." >&2
  exit 1
fi

if [[ -z "${PASSPHRASE:-}" ]]; then
  read -r -s -p "GPG passphrase: " PASSPHRASE
  printf '\n'
fi
if [[ -z "$PASSPHRASE" ]]; then
  echo "ERROR: Passphrase cannot be empty" >&2
  exit 1
fi
export -n PASSPHRASE
tmp_dir="$(mktemp -d)"

if [[ -z "$backup" ]]; then
  if ! list="$(rclone lsf "dropbox:${dropbox_path}" --files-only)"; then
    echo "ERROR: Cannot list Kutt backups at dropbox:${dropbox_path}." >&2
    exit 1
  fi
  latest="$(printf '%s\n' "$list" \
    | grep -E '^kutt_[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}\.tar\.zst\.gpg$' \
    | LC_ALL=C sort | tail -n 1 || true)"
  if [[ -z "$latest" ]]; then
    echo "ERROR: No Kutt backup found at dropbox:${dropbox_path}." >&2
    exit 1
  fi
  echo "Downloading Kutt backup: $latest"
  backup="$tmp_dir/backup.tar.zst.gpg"
  rclone copyto "dropbox:${dropbox_path}/$latest" "$backup"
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

docker network inspect knowledge_network >/dev/null
cd "$script_dir"
docker compose config -q
if [[ -z "$mode" ]]; then
  if ! read -r -p "Replace the Kutt database with this backup? [y/N] " answer ||
     [[ "$answer" != y && "$answer" != Y ]]; then
    echo "Restore cancelled."
    exit 1
  fi
fi

running_backup="$(docker ps -q --filter 'name=^/filedata-backup$')"
if [[ -n "$running_backup" ]]; then
  docker stop filedata-backup >/dev/null
  backup_was_running=true
fi
docker compose down
docker volume inspect kutt_filedata >/dev/null 2>&1 || docker volume create kutt_filedata
tar -cf - -C "$tmp_dir" data.sqlite \
  | docker run --rm -i -v kutt_filedata:/restore alpine:3.24.4 \
    sh -ec 'rm -f /restore/data.sqlite /restore/data.sqlite-wal /restore/data.sqlite-shm /restore/data.sqlite-journal; tar -xf - -C /restore'
docker compose up -d

for _ in {1..60}; do
  if docker exec kutt node -e \
    "require('http').get('http://127.0.0.1:3000/create-admin', r => {r.resume(); if (r.statusCode !== 200 && r.statusCode !== 302) process.exit(1)}).on('error', () => process.exit(1))"; then
    echo "Kutt restored and responding."
    exit 0
  fi
  sleep 2
done
echo "ERROR: Kutt did not respond after restore; inspect docker logs kutt." >&2
exit 1
