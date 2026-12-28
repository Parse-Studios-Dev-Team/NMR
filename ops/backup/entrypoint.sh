#!/bin/sh
# The backup service does not use env_file. A `docker compose run -e` can still
# inject names. PYTHONPATH/PYTHONHOME/PYTHONSTARTUP and LD_*/DYLD_* must not
# reach Python. The dynamic linker reads LD_* before this script, so those
# names have to be absent from the container environment; this exits before
# Python if one is present anyway.
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export TMPDIR=/tmp/nmr-backup-private
unset TMP TEMP
for name in $(env | awk -F= '{print $1}'); do
  case "$name" in
    PYTHONPATH|PYTHONHOME|PYTHONSTARTUP|LD_AUDIT|LD_*|DYLD_*|OPENSSL_*)
      echo "backup sidecar refuses $name" >&2
      exit 1
      ;;
  esac
done
mkdir -p /tmp/nmr-backup-private
chmod 700 /tmp/nmr-backup-private
if [ "$1" = "python" ] || [ "$1" = "python3" ]; then
  shift
  if command -v python >/dev/null 2>&1; then
    exec python -I "$@"
  fi
  exec python3 -I "$@"
fi
exec "$@"
