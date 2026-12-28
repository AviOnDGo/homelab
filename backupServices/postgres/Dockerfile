FROM postgres:19.0-alpine@sha256:6b82e2d3451fb17269ec8993e3aaad8e02f8d729c8c207a0a3cb83a3e938b6b8

RUN apk add --no-cache rclone curl bash findutils gnupg zstd

COPY db-backup-script.sh /usr/local/bin/backup-script.sh
RUN chmod 755 /usr/local/bin/backup-script.sh
