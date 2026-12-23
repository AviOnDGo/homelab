FROM postgres:19.0-alpine@sha256:5ff02674c0b20dbb699e58729e56619dec69c9f3f691f303b629c0326f552c89

RUN apk add --no-cache rclone curl bash findutils gnupg zstd

COPY db-backup-script.sh /usr/local/bin/backup-script.sh
RUN chmod 755 /usr/local/bin/backup-script.sh
