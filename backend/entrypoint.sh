#!/bin/sh
# The secrets mount is created by root. The API runs as appuser.
# setpriv replaces this process, so pid 1 is appuser.
set -eu
if [ "$(id -u)" -eq 0 ]; then
  mkdir -p /run/nmr-owner
  chown appuser:appuser /run/nmr-owner
  chmod 0700 /run/nmr-owner
  exec setpriv --reuid=appuser --regid=appuser --init-groups --inh-caps=-all -- "$@"
fi
exec "$@"
