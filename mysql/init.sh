#!/bin/sh
set -eu
WEBM_SCHEMA="$(sed -e 's/@PK@/BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY/g'   -e 's/@ID@/BIGINT UNSIGNED/g' -e 's/@EXACT@/COLLATE utf8mb4_0900_bin/g'   -e 's/@ENGINE@/ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci/g' "${WEBM_SCHEMA_FILE:-/schema/webm.sql}")"
MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root --protocol=socket webm <<SQL
$WEBM_SCHEMA
CREATE INDEX ix_memb_org_rol ON membresia_organizacion(id_organizacion,rol,fecha_salida);
CREATE INDEX ix_ct_org_estado ON contrato(id_organizacion,estado,fecha_creacion);
CREATE INDEX ix_ct_responsable ON contrato(id_organizacion,id_responsable);
CREATE INDEX ix_campo_pagina ON campo_documento(id_contrato,pagina);
CREATE INDEX ix_auditoria_org_fecha ON evento_auditoria(id_organizacion,fecha_hora);
REVOKE ALL PRIVILEGES ON webm.* FROM 'webm'@'%';
GRANT SELECT, INSERT ON webm.evento_auditoria TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.usuario TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.organizacion TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.membresia_organizacion TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.contrato TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.documento_pdf TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON webm.campo_documento TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON webm.participante_firma TO 'webm'@'%';
GRANT SELECT, INSERT ON webm.firma_confirmada TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.invitacion_firma TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.desafio_otp TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.sesion_usuario TO 'webm'@'%';
GRANT SELECT, INSERT, DELETE ON webm.sesion_externa TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON webm.limite_solicitud TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE ON webm.invitacion_membresia TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON webm.desafio_cuenta TO 'webm'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON webm.desafio_recuperacion TO 'webm'@'%';
SQL
