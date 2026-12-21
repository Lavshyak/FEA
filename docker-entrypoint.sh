#!/bin/sh
set -eu

# Если ключ шифрования не задан через FEA_ENCRYPTION_KEY и файла ещё нет —
# генерируем его в /data (или в путь из FEA_ENCRYPTION_KEY_FILE).
if [ -z "${FEA_ENCRYPTION_KEY:-}" ]; then
    key_file="${FEA_ENCRYPTION_KEY_FILE:-/data/cookie.key}"
    if [ ! -s "$key_file" ]; then
        python -m fea keygen --path "$key_file"
    fi
fi

exec python -m fea "$@"
