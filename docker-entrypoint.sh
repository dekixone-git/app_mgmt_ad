#!/bin/sh
set -eu

if [ "$(id -u)" != "0" ]; then
    echo "ERROR: entrypoint harus berjalan sebagai root agar dapat menyiapkan CA, /data, dan secret sebelum drop ke appuser" >&2
    exit 1
fi

DATA_DIR="${ADADMIN_DATA_DIR:-/data}"
CA_DIR="/usr/local/share/ca-certificates"
KEY_FILE="${ADADMIN_SERVICE_KEY_FILE:-/run/secrets/ad_service_key}"

if ls "$CA_DIR"/*.crt >/dev/null 2>&1; then
    update-ca-certificates
fi

mkdir -p "$DATA_DIR"
chown -R appuser:appuser "$DATA_DIR"

if [ -z "${ADADMIN_SERVICE_KEY:-}" ] && [ -f "$KEY_FILE" ]; then
    ADADMIN_SERVICE_KEY="$(tr -d '[:space:]' < "$KEY_FILE")"
    export ADADMIN_SERVICE_KEY
fi
if [ -z "${ADADMIN_SERVICE_KEY:-}" ]; then
    echo "ERROR: kunci service account belum tersedia di $KEY_FILE; isi secrets/ad_service.key sebelum menjalankan container" >&2
    exit 1
fi

exec setpriv --reuid=10001 --regid=10001 --clear-groups "$@"
