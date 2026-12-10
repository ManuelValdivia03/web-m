#!/bin/sh
set -eu

definition="$(sed -n -e '/^CREATE TABLE IF NOT EXISTS desafio_cuenta (/,/^).*;/p' \
  -e '/^CREATE TABLE IF NOT EXISTS desafio_recuperacion (/,/^).*;/p' /schema/webm.sql)"
test -n "$definition"
MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root --protocol=socket webm <<SQL
$(printf '%s\n' "$definition" | sed -e 's/@EXACT@/COLLATE utf8mb4_0900_bin/g' \
  -e 's/@ENGINE@/ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci/g')
GRANT SELECT, INSERT, UPDATE, DELETE ON webm.desafio_cuenta TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON webm.desafio_recuperacion TO 'webm'@'%';
SQL
