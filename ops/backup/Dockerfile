FROM python:3.12-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl openssl postgresql-client \
    && rm -rf /var/lib/apt/lists/* \
    && arch="$(uname -m)" \
    && case "$arch" in \
        x86_64) age_arch=amd64 ;; \
        aarch64) age_arch=arm64 ;; \
        *) echo "unsupported arch: $arch" && exit 1 ;; \
      esac \
    && case "$age_arch" in \
        amd64) age_sha=7df45a6cc87d4da11cc03a539a7470c15b1041ab2b396af088fe9990f7c79d50 ;; \
        arm64) age_sha=57fd79a7ece5fe501f351b9dd51a82fbee1ea8db65a8839db17f5c080245e99f ;; \
      esac \
    && curl -fsSL "https://github.com/FiloSottile/age/releases/download/v1.2.1/age-v1.2.1-linux-${age_arch}.tar.gz" -o /tmp/age.tar.gz \
    && echo "${age_sha}  /tmp/age.tar.gz" | sha256sum -c - \
    && tar -xz -C /usr/local/bin --strip-components=1 -f /tmp/age.tar.gz age/age age/age-keygen \
    && rm -f /tmp/age.tar.gz

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml .
COPY nmr_backup ./nmr_backup
RUN pip install --no-cache-dir --no-deps .
COPY entrypoint.sh /usr/local/bin/nmr-backup-entrypoint

RUN useradd -m nmrbackup \
    && mkdir -p /backups /replicas/icloud /tmp/nmr-backup-private \
    && chmod 755 /usr/local/bin/nmr-backup-entrypoint \
    && chmod 700 /tmp/nmr-backup-private \
    && chown -R nmrbackup:nmrbackup /app /backups /replicas /tmp/nmr-backup-private

USER nmrbackup

ENV PYTHONUNBUFFERED=1
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ENV TMPDIR=/tmp/nmr-backup-private
ENV NMR_BACKUP_ROOT=/backups
ENV NMR_BACKUP_ICLOUD_DIR=/replicas/icloud

ENTRYPOINT ["/usr/local/bin/nmr-backup-entrypoint"]
CMD ["python", "-m", "nmr_backup.main"]
