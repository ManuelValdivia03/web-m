#!/bin/sh
set -eu
umask 077

destination="$1/current"
if [ -d "$destination" ]; then
  for file in otp.key plataforma.key plataforma.crt; do
    if [ ! -s "$destination/$file" ]; then
      printf '%s\n' 'Falta un archivo de la plataforma en el volumen webm-secrets.' >&2
      exit 1
    fi
  done
  exit 0
fi

stage="$(mktemp -d "$1/.new.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
openssl rand -hex 32 > "$stage/otp.key"
openssl req -x509 -newkey rsa:3072 -sha256 -days 365 -nodes \
  -subj '/CN=Foliario Plataforma Academica' -addext 'keyUsage=critical,digitalSignature' \
  -keyout "$stage/plataforma.key" -out "$stage/plataforma.crt" 2>/dev/null
chown -R 10001:10001 "$stage"
mv -T "$stage" "$destination"
