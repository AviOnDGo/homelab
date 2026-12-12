FROM alpine:3.25.0@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc

RUN apk add --no-cache rclone curl bash findutils gnupg tar zstd

COPY filedata-backup-script.sh /usr/local/bin/backup-script.sh
COPY configure-rclone.sh /usr/local/bin/configure-rclone.sh
RUN chmod 755 /usr/local/bin/backup-script.sh /usr/local/bin/configure-rclone.sh
