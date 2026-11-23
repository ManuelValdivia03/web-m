#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
mkdir -p secrets
if [ ! -f .env ]; then
  printf 'MYSQL_PASSWORD=%s\nMYSQL_ROOT_PASSWORD=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 32)" > .env
fi
if [ ! -f secrets/otp.key ]; then
  openssl rand -hex 32 > secrets/otp.key
fi
if [ ! -f secrets/plataforma.key ] && [ ! -f secrets/plataforma.crt ]; then
  openssl req -x509 -newkey rsa:3072 -sha256 -days 365 -nodes \
    -subj '/CN=Foliario Plataforma Academica' -addext 'keyUsage=critical,digitalSignature' \
    -keyout secrets/plataforma.key -out secrets/plataforma.crt
fi
if [ ! -s secrets/plataforma.key ] || [ ! -s secrets/plataforma.crt ]; then
  printf '%s\n' 'Falta la clave o el certificado asociado en secrets/.' >&2
  exit 1
fi
if [ "${1:-}" != "--solo-archivos" ]; then
  # Solo la cuenta de servicio del contenedor recibe acceso de lectura.
  if ! command -v setfacl >/dev/null 2>&1; then
    printf '%s\n' 'Instala el paquete acl para permitir que el contenedor lea los secretos.' >&2
    exit 1
  fi
  setfacl -m u:10001:--x secrets
  setfacl -m u:10001:r-- secrets/otp.key secrets/plataforma.key secrets/plataforma.crt
fi
