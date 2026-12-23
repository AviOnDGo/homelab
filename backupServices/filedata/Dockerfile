FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e

RUN apk add --no-cache rclone curl bash findutils gnupg tar zstd

COPY filedata-backup-script.sh /usr/local/bin/backup-script.sh
COPY configure-rclone.sh /usr/local/bin/configure-rclone.sh
RUN chmod 755 /usr/local/bin/backup-script.sh /usr/local/bin/configure-rclone.sh
