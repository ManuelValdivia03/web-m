CREATE TABLE IF NOT EXISTS desafio_cuenta (
 hash_desafio BINARY(32) NOT NULL PRIMARY KEY,
 proposito VARCHAR(12) @EXACT@ NOT NULL CHECK(proposito IN ('Registro','Contrasena')),
 correo VARCHAR(254) @EXACT@ NOT NULL,
 nombre VARCHAR(150),
 credencial_nueva VARCHAR(255) NOT NULL,
 vinculacion BINARY(32),
 verificador BINARY(32) NOT NULL,
 fecha_expiracion DATETIME(6) NOT NULL,
 intentos_fallidos INT NOT NULL DEFAULT 0,
 CHECK((proposito='Registro' AND nombre IS NOT NULL AND vinculacion IS NULL)
    OR (proposito='Contrasena' AND nombre IS NULL AND vinculacion IS NOT NULL))
) @ENGINE@;
CREATE TABLE IF NOT EXISTS desafio_recuperacion (
 hash_desafio BINARY(32) NOT NULL PRIMARY KEY,
 correo VARCHAR(254) @EXACT@ NOT NULL,
 vinculacion BINARY(32) NOT NULL,
 verificador BINARY(32) NOT NULL,
 fecha_expiracion DATETIME(6) NOT NULL,
 intentos_fallidos INT NOT NULL DEFAULT 0
) @ENGINE@;
CREATE TABLE IF NOT EXISTS usuario (
 id_usuario @PK@,
 nombre VARCHAR(150) NOT NULL,
 correo_electronico VARCHAR(254) @EXACT@ NOT NULL UNIQUE,
 credencial_autenticacion VARCHAR(255) NOT NULL
) @ENGINE@;
CREATE TABLE IF NOT EXISTS organizacion (
 id_organizacion @PK@,
 nombre VARCHAR(180) NOT NULL,
 fecha_creacion DATETIME(6) NOT NULL
) @ENGINE@;
CREATE TABLE IF NOT EXISTS membresia_organizacion (
 id_membresia @PK@,
 id_usuario @ID@ NOT NULL,
 id_organizacion @ID@ NOT NULL,
 rol VARCHAR(24) @EXACT@ NOT NULL CHECK(rol IN ('Administrador','GestorContratos','Miembro')),
 fecha_ingreso DATETIME(6) NOT NULL,
 fecha_salida DATETIME(6),
 id_organizacion_activa @ID@ GENERATED ALWAYS AS (CASE WHEN fecha_salida IS NULL THEN id_organizacion ELSE NULL END) STORED,
 UNIQUE(id_usuario,id_organizacion_activa),
 FOREIGN KEY(id_usuario) REFERENCES usuario(id_usuario),
 FOREIGN KEY(id_organizacion) REFERENCES organizacion(id_organizacion),
 CHECK(fecha_salida IS NULL OR fecha_salida >= fecha_ingreso)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS contrato (
 id_contrato @PK@,
 id_organizacion @ID@ NOT NULL,
 id_creador @ID@ NOT NULL,
 id_responsable @ID@ NOT NULL,
 titulo VARCHAR(180) NOT NULL,
 revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),
 estado VARCHAR(20) @EXACT@ NOT NULL CHECK(estado IN ('Borrador','PendienteFirma','EnProceso','Completado','Rechazado','Cancelado')),
 fecha_creacion DATETIME(6) NOT NULL,
 fecha_inicio_firma DATETIME(6),
 id_contrato_anterior @ID@ UNIQUE,
 UNIQUE(id_contrato,id_organizacion),
 FOREIGN KEY(id_organizacion) REFERENCES organizacion(id_organizacion),
 FOREIGN KEY(id_creador) REFERENCES usuario(id_usuario),
 FOREIGN KEY(id_responsable) REFERENCES usuario(id_usuario),
 FOREIGN KEY(id_contrato_anterior,id_organizacion) REFERENCES contrato(id_contrato,id_organizacion),
 CHECK(fecha_inicio_firma IS NULL OR fecha_inicio_firma >= fecha_creacion)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS documento_pdf (
 id_documento @PK@,
 id_contrato @ID@ NOT NULL,
 finalidad VARCHAR(16) @EXACT@ NOT NULL CHECK(finalidad IN ('Original','Final','AuditTrail')),
 referencia_archivo VARCHAR(64) @EXACT@ NOT NULL UNIQUE,
 hash_sha256 BINARY(32) NOT NULL,
 fecha_incorporacion DATETIME(6) NOT NULL,
 UNIQUE(id_contrato,finalidad), UNIQUE(id_documento,id_contrato),
 FOREIGN KEY(id_contrato) REFERENCES contrato(id_contrato)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS participante_firma (
 id_participante @PK@,
 id_contrato @ID@ NOT NULL,
 tipo_participante VARCHAR(8) @EXACT@ NOT NULL CHECK(tipo_participante IN ('Interno','Externo')),
 id_usuario @ID@,
 nombre VARCHAR(150) NOT NULL,
 correo_electronico VARCHAR(254) @EXACT@ NOT NULL,
 orden_firma SMALLINT NOT NULL CHECK(orden_firma>=1),
 estado_participacion VARCHAR(12) @EXACT@ NOT NULL CHECK(estado_participacion IN ('Pendiente','Firmada','Rechazada')),
 UNIQUE(id_contrato,orden_firma), UNIQUE(id_participante,id_contrato),
 FOREIGN KEY(id_usuario) REFERENCES usuario(id_usuario),
 FOREIGN KEY(id_contrato) REFERENCES contrato(id_contrato)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS campo_documento (
 id_campo @PK@,
 id_contrato @ID@ NOT NULL,
 id_documento_original @ID@ NOT NULL,
 tipo VARCHAR(8) @EXACT@ NOT NULL CHECK(tipo IN ('Firma','Texto','Fecha')),
 pagina SMALLINT NOT NULL CHECK(pagina>=1),
 x DECIMAL(12,4) NOT NULL, y DECIMAL(12,4) NOT NULL,
 ancho DECIMAL(12,4) NOT NULL, alto DECIMAL(12,4) NOT NULL,
 valor_configurado VARCHAR(1000),
 id_participante @ID@,
 FOREIGN KEY(id_documento_original,id_contrato) REFERENCES documento_pdf(id_documento,id_contrato),
 FOREIGN KEY(id_participante,id_contrato) REFERENCES participante_firma(id_participante,id_contrato),
 CHECK(x>=0 AND y>=0 AND ancho>0 AND alto>0)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS firma_confirmada (
 id_firma @PK@,
 id_participante @ID@ NOT NULL UNIQUE,
 referencia_firma_visual VARCHAR(64) @EXACT@ NOT NULL UNIQUE,
 fecha_confirmacion DATETIME(6) NOT NULL,
 hash_firma_visual BINARY(32) NOT NULL,
 FOREIGN KEY(id_participante) REFERENCES participante_firma(id_participante)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS invitacion_firma (
 id_invitacion @PK@,
 id_participante @ID@ NOT NULL,
 referencia_token_seguro BINARY(32) NOT NULL UNIQUE,
 fecha_emision DATETIME(6) NOT NULL,
 fecha_expiracion DATETIME(6) NOT NULL,
 estado_invitacion VARCHAR(12) @EXACT@ NOT NULL CHECK(estado_invitacion IN ('Activa','Revocada','Expirada','Cerrada')),
 id_participante_reservado @ID@ GENERATED ALWAYS AS (CASE WHEN estado_invitacion='Activa' THEN id_participante ELSE NULL END) STORED UNIQUE,
 FOREIGN KEY(id_participante) REFERENCES participante_firma(id_participante),
 CHECK(fecha_expiracion>fecha_emision)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS desafio_otp (
 id_desafio @PK@,
 id_invitacion @ID@ NOT NULL,
 verificador_protegido BINARY(32) NOT NULL,
 fecha_emision DATETIME(6) NOT NULL,
 fecha_expiracion DATETIME(6) NOT NULL,
 intentos_fallidos SMALLINT NOT NULL DEFAULT 0,
 fecha_uso DATETIME(6),
 estado_desafio VARCHAR(12) @EXACT@ NOT NULL CHECK(estado_desafio IN ('Vigente','Usado','Invalidado','Expirado')),
 id_invitacion_reservada @ID@ GENERATED ALWAYS AS (CASE WHEN estado_desafio='Vigente' THEN id_invitacion ELSE NULL END) STORED UNIQUE,
 FOREIGN KEY(id_invitacion) REFERENCES invitacion_firma(id_invitacion),
 CHECK(fecha_expiracion>fecha_emision AND (estado_desafio<>'Usado' OR fecha_uso IS NOT NULL))
) @ENGINE@;
CREATE TABLE IF NOT EXISTS sesion_usuario (
 id_sesion @PK@,
 id_usuario @ID@ NOT NULL,
 hash_token_sesion BINARY(32) NOT NULL UNIQUE,
 fecha_creacion DATETIME(6) NOT NULL,
 fecha_ultima_actividad DATETIME(6) NOT NULL,
 fecha_expiracion DATETIME(6) NOT NULL,
 fecha_revocacion DATETIME(6),
 FOREIGN KEY(id_usuario) REFERENCES usuario(id_usuario),
 CHECK(fecha_expiracion>fecha_creacion AND fecha_ultima_actividad>=fecha_creacion)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS sesion_externa (
 id_sesion @PK@,
 id_invitacion @ID@ NOT NULL,
 hash_token_sesion BINARY(32) NOT NULL UNIQUE,
 fecha_expiracion DATETIME(6) NOT NULL,
 FOREIGN KEY(id_invitacion) REFERENCES invitacion_firma(id_invitacion)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS invitacion_membresia (
 id_invitacion_membresia @PK@,
 id_organizacion @ID@ NOT NULL,
 id_invitador @ID@ NOT NULL,
 correo_destino VARCHAR(254) @EXACT@ NOT NULL,
 rol_propuesto VARCHAR(24) @EXACT@ NOT NULL CHECK(rol_propuesto IN ('Administrador','GestorContratos','Miembro')),
 hash_token BINARY(32) NOT NULL UNIQUE,
 fecha_emision DATETIME(6) NOT NULL,
 fecha_expiracion DATETIME(6) NOT NULL,
 fecha_aceptacion DATETIME(6),
 id_usuario_aceptante @ID@,
 estado VARCHAR(12) @EXACT@ NOT NULL CHECK(estado IN ('Pendiente','Aceptada','Revocada','Expirada')),
 correo_pendiente VARCHAR(254) @EXACT@ GENERATED ALWAYS AS (CASE WHEN estado='Pendiente' THEN correo_destino ELSE NULL END) STORED,
 UNIQUE(id_organizacion,correo_pendiente),
 FOREIGN KEY(id_organizacion) REFERENCES organizacion(id_organizacion),
 FOREIGN KEY(id_invitador) REFERENCES usuario(id_usuario),
 FOREIGN KEY(id_usuario_aceptante) REFERENCES usuario(id_usuario),
 CHECK(fecha_expiracion>fecha_emision AND (estado<>'Aceptada' OR fecha_aceptacion IS NOT NULL))
) @ENGINE@;
CREATE TABLE IF NOT EXISTS evento_auditoria (
 id_evento @PK@,
 id_contrato @ID@ NOT NULL,
 id_organizacion @ID@ NOT NULL,
 secuencia @ID@ NOT NULL CHECK(secuencia>=1),
 tipo_evento VARCHAR(64) @EXACT@ NOT NULL,
 tipo_actor VARCHAR(12) @EXACT@ NOT NULL CHECK(tipo_actor IN ('Usuario','Externo','Sistema')),
 id_usuario_actor @ID@, id_participante_actor @ID@,
 fecha_hora DATETIME(6) NOT NULL,
 direccion_ip VARBINARY(16),
 datos_evento JSON NOT NULL,
 hash_anterior BINARY(32) NOT NULL,
 hash_actual BINARY(32) NOT NULL,
 version_canonica SMALLINT NOT NULL CHECK(version_canonica=1),
 UNIQUE(id_contrato,secuencia),
 FOREIGN KEY(id_contrato,id_organizacion) REFERENCES contrato(id_contrato,id_organizacion),
 FOREIGN KEY(id_usuario_actor) REFERENCES usuario(id_usuario),
 FOREIGN KEY(id_participante_actor,id_contrato) REFERENCES participante_firma(id_participante,id_contrato)
) @ENGINE@;
CREATE TABLE IF NOT EXISTS limite_solicitud (
 clave BINARY(32) PRIMARY KEY,
 inicio BIGINT NOT NULL,
 intentos INTEGER NOT NULL
) @ENGINE@;
