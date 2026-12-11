# Quorum

Aplicación para organizar contratos PDF, definir flujos secuenciales de firma manuscrita y emitir un PDF final con firma criptográfica de plataforma y un comprobante de auditoría.

## Inicio local en Windows con MySQL 8.4

Abre Docker Desktop en modo de contenedores Linux. Desde PowerShell, en la carpeta `web-m`, ejecuta:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\configurar-local.ps1
```

El script genera las credenciales en `.env` si el archivo aún no existe y levanta la aplicación. Docker genera el certificado de firma y la clave OTP en el volumen privado `webm-secrets`. Conserva `.env` y ese volumen para mantener el acceso a la base de datos y las llaves de la plataforma al reiniciar.

Abre [Quorum](https://localhost:8443) y [Mailpit](http://localhost:8025). Para consultar el estado, apagar la aplicación o exportar la CA de HTTPS local, usa los mismos archivos de Compose:

```powershell
docker compose -f compose.yaml -f compose.windows.yaml ps
docker compose -f compose.yaml -f compose.windows.yaml cp web:/data/caddy/pki/authorities/local/root.crt ./caddy-local.crt
docker compose -f compose.yaml -f compose.windows.yaml stop
```

## Inicio local en Linux con MySQL 8.4

Requisitos de la máquina anfitriona: Docker con Compose, OpenSSL y `setfacl` (paquete `acl` en Ubuntu o Debian). Ejecuta los comandos desde la carpeta `web-m`.

```sh
./configurar-local.sh
docker compose up -d --wait db
docker compose exec -T db sh /schema/cuenta-otp.sh
docker compose up --build -d
docker compose ps
```

Abre [Quorum](https://localhost:8443) y crea tu cuenta y una organización. El correo de este entorno se captura en [Mailpit](http://localhost:8025). Para que el navegador confíe en el HTTPS local, instala en tu equipo la CA de Caddy. Puedes exportarla con este comando y retirarla del almacén de confianza cuando termine la prueba.

```sh
docker compose cp web:/data/caddy/pki/authorities/local/root.crt ./caddy-local.crt
```

El certificado X.509 generado para el entorno local es autofirmado y corresponde a la firma del PDF, independientemente del certificado HTTPS. Un visor puede verificar la firma con el certificado de plataforma y mostrar que el emisor carece de confianza hasta que se configure en su almacén. El proyecto usa OpenSSL para verificar la firma CMS contra el certificado configurado antes de publicar el PDF.

## Correo de prueba

La instalación local envía invitaciones, avisos y códigos a [Mailpit](http://localhost:8025). Ahí aparecen incluso si el destinatario escrito es una cuenta de Gmail u Outlook. La bandeja de esa cuenta solo recibe mensajes cuando configuras un SMTP real, descrito más adelante. En Quorum, **Bandeja de prueba** abre Mailpit y cada operación indica si el servidor de correo aceptó el envío.

Para comprobarlo, invita a un integrante o inicia un flujo con un firmante externo. Abre el mensaje en Mailpit. En el acceso externo, pulsa **Enviar código** y vuelve a la bandeja para leer el OTP. Los enlaces locales se abren desde el equipo donde corre Quorum. El volumen de Mailpit conserva los mensajes nuevos entre reinicios y recreaciones del contenedor.

Los responsables pueden usar **Reenviar aviso al creador** en contratos rechazados o completados. El reenvío queda registrado en la auditoría.

## Enviar correo a buzones reales

Si usas Gmail como remitente y tu cuenta admite contraseñas de aplicación, activa la verificación en dos pasos y genera una contraseña de aplicación. Añade estos valores a tu archivo `.env` local y conserva la configuración de MySQL que ya tiene.

```dotenv
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_MODE=starttls
SMTP_USER=tu-cuenta@gmail.com
SMTP_FROM="Quorum <tu-cuenta@gmail.com>"
SMTP_PASSWORD=contraseña_de_aplicacion_sin_espacios
```

Vuelve a ejecutar el script de arranque y emite una invitación nueva. El remitente autorizado se configura con `SMTP_USER` y `SMTP_FROM`. El destinatario se selecciona en Quorum. Si `WEBM_URL` apunta a `localhost`, el enlace del mensaje solo abre Quorum en la computadora que lo ejecuta. Para compañeros que firman desde sus propios equipos, consulta la sección de despliegue.

- [Contraseñas de aplicación de Google](https://support.google.com/accounts/answer/185833)
- [Configuración SMTP de Gmail](https://support.google.com/a/answer/176600)

## Recorrido de prueba

1. Registra una cuenta, abre el correo en Mailpit e introduce el código en **Verifica tu cuenta**. Después crea una organización. Tu cuenta recibe el rol Administrador.
2. En **Integrantes**, invita a otra cuenta. Abre el enlace en Mailpit y elige **Iniciar sesión con el correo invitado** o **Crear cuenta con el correo invitado**. Luego pulsa **Aceptar invitación**. Puedes usar perfiles de navegador separados para conservar abierta la sesión del administrador mientras pruebas otra cuenta.
3. Crea un contrato y carga un PDF. En el borrador agrega firmantes internos o externos. Ordena la lista con los controles de cada firmante y arrastra campos sobre la página. También puedes agregarlos con los botones y ajustar su posición en puntos PDF. Cada firmante requiere al menos un campo de firma.
4. Guarda e inicia el flujo. En el acceso externo, abre la invitación del turno y solicita el código de seis dígitos. Revisa el PDF, dibuja la firma y confirma. Si rechazas, un responsable podrá crear un borrador sucesor. Si falla el cierre después de la última firma, el responsable verá **Generar documentos finales**.
5. Descarga el PDF firmado y el comprobante desde el contrato completado. El externo recibe un enlace de entrega y vuelve a verificar su correo. Para comparar el corte de la cadena desde **Auditoría**, usa la secuencia y el SHA-256 del evento de cierre que figuran en una copia del comprobante conservada de forma independiente.

## Código

| Ubicación | Responsabilidad |
| --- | --- |
| `webm/domain.py` | Estados, reglas de autorización, geometría y cadena de auditoría |
| `webm/accounts.py`, `webm/contracts.py` | Casos de uso de cuentas, organizaciones, contratos, firmas, OTP y cierre |
| `webm/db.py`, `webm/schema.sql`, `mysql/init.sh` | Transacciones, esquema MySQL y permisos. La cuenta de aplicación puede leer e insertar eventos |
| `webm/adapters.py`, `webm/pdf.py`, `webm/documents.py` | Archivos privados, correo, verificación de credenciales y generación de PDF |
| `webm/app.py`, `webm/static/`, `webm/templates/` | API HTTP e interfaz |
| `tests/test_webm.py` | Pruebas de flujos críticos |

La aplicación almacena referencias opacas a los archivos y mantiene el PDF original en almacenamiento privado. Los cambios de estado y auditoría usan transacciones. El cierre prepara los dos PDF, comprueba que el contrato sigue listo y publica sus referencias al confirmar la transacción. El comprobante registra el corte de la cadena, mientras que su propio hash queda en los metadatos de MySQL. La comprobación de un posible truncamiento requiere una referencia conservada fuera de la cadena.

El correo se envía después de guardar los cambios. Si el servidor SMTP falla, la aplicación indica que el cambio quedó guardado. Puedes volver a emitir la invitación de integrante, el turno, el código o el enlace de entrega desde su pantalla. Los avisos al creador se envían al producirse el rechazo o cierre y su entrega depende de la respuesta del servidor SMTP.

## Configuración de un entorno accesible por los firmantes

Configura un dominio HTTPS que puedan abrir los destinatarios, el mismo origen en `WEBM_URL` y el nombre correspondiente en Caddy. El ejemplo de Compose enlaza los puertos únicamente a localhost. Para un servidor externo, ajusta los puertos y la exposición del proxy, usa TLS con certificado confiable para ese dominio y conserva MySQL y el backend en redes privadas. Configura `SMTP_HOST`, `SMTP_PORT`, `SMTP_MODE=starttls` o `ssl`, `SMTP_FROM` y, cuando aplique, `SMTP_USER` y `SMTP_PASSWORD`. Usa como remitente una dirección autorizada por el proveedor y define estas variables en tu `.env` local. Sustituye Mailpit por el servidor SMTP correspondiente a ese entorno.

Monta en modo de solo lectura las llaves, el certificado y la clave HMAC. La cuenta de aplicación del ejemplo utiliza UID 10001. Establece `WEBM_CERT_PASSWORD` en el servicio cuando la clave PEM esté cifrada. Custodia por separado el certificado, la clave privada y la CA de HTTPS. Los límites de sesión y OTP se pueden ajustar mediante `WEBM_SESSION_IDLE_MIN`, `WEBM_OTP_MIN` y `WEBM_OTP_ATTEMPTS` en el entorno del servicio. El ejemplo usa 30 minutos de inactividad, OTP de 10 minutos y cinco intentos por código.

### Política de contraseñas

Al registrar una cuenta o cambiar su contraseña, Quorum acepta de 15 a 128 caracteres después de normalizar Unicode en NFC. Admite frases con espacios y aplica una lista de bloqueo local para valores comunes, variantes de Quorum y coincidencias con los datos de la cuenta. La lista incluye las entradas de al menos 15 caracteres del listado de Django y conserva su licencia en `webm/common-passwords.LICENSE`. Las credenciales se almacenan con scrypt y sal individual.

Las cuentas existentes pueden usar su contraseña anterior para entrar y actualizarla desde **Mi perfil → Cambiar contraseña**. Escribe la contraseña actual y la nueva, solicita el código por correo y confírmalo en Quorum. El cambio revoca las sesiones anteriores y mantiene abierta la del navegador que lo confirmó. Los códigos de registro y cambio de contraseña son de un solo uso, con una caducidad predeterminada de 10 minutos y un máximo de cinco intentos. La política sigue las recomendaciones de longitud y verificación de [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b.html#passwordver).

### Recuperar una contraseña

En la pantalla de inicio de sesión, elige **¿Olvidaste tu contraseña?** e introduce tu correo. Si tienes una cuenta con ese correo, recibirás un código de seis dígitos. En el entorno local se recibe en Mailpit. Introduce el código y confirma la nueva contraseña. Quorum revoca las sesiones anteriores y te devuelve al inicio de sesión.

### Respaldo y restauración

El script de respaldo requiere Python 3.11 o posterior en el equipo y se ejecuta desde la raíz del repositorio. Consulta el nombre de tu proyecto con `docker compose ls` y sustituye `web-m` si aparece otro nombre. En Windows usa ambos archivos Compose y agrega `--windows` al script. En Linux omite `-f compose.windows.yaml` y `--windows`.

```powershell
docker compose -p web-m -f compose.yaml -f compose.windows.yaml stop web app
python scripts/respaldo.py crear local/quorum-copia --proyecto web-m --windows
docker compose -p web-m -f compose.yaml -f compose.windows.yaml up -d
```

El respaldo contiene los datos de MySQL, los documentos privados y sus huellas SHA-256. Conserva esta carpeta en almacenamiento privado y guarda por separado el certificado, la llave de firma y la clave OTP de la instalación. En Windows esos archivos se encuentran en `/run/webm/current` dentro del servicio `app`. En Linux se encuentran en la carpeta `secrets/`. Guarda también la configuración necesaria para reconstruir el entorno. Programa la frecuencia de copia según tu despliegue.

Para restaurar, utiliza un proyecto Compose nuevo con la misma versión del esquema y volúmenes vacíos. El script valida el respaldo antes de importar.

```powershell
docker compose -p quorum-restauracion -f compose.yaml -f compose.windows.yaml up -d --wait db
python scripts/respaldo.py restaurar local/quorum-copia --proyecto quorum-restauracion --windows
```

Monta los secretos de la instalación original en el entorno restaurado antes de arrancar la aplicación. Si pruebas ambos entornos en el mismo equipo, detén el entorno original antes de iniciar el restaurado para liberar los puertos. Comprueba que puedes descargar un contrato firmado y su comprobante, y verifica ambos desde **Auditoría**. Si la importación falla después de copiar archivos, reintenta con otro proyecto vacío. Las metas de rendimiento y disponibilidad requieren medición en el entorno de despliegue.

## Pruebas de desarrollo

El entorno de verificación rápida usa SQLite con las mismas tablas y controles transaccionales equivalentes para desarrollo. El despliegue del proyecto usa MySQL.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt httpx
python -m unittest discover -s tests -v
```

Para repetir las pruebas con MySQL, prepara un esquema descartable con nombre que comience con `webm_test`, aplica el DDL de `webm/schema.sql` expandiendo los marcadores según `mysql/init.sh` y otorga los permisos del ejemplo. Configura `WEBM_TEST_MYSQL=1`, `MYSQL_DATABASE`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER` y `MYSQL_PASSWORD` antes de lanzar la misma suite. Usa un esquema de prueba separado de los datos reales.

Para ejecutar la interfaz sin Docker durante desarrollo, necesitas Python 3.12, OpenSSL y un SMTP local. Tras instalar dependencias, ejecuta lo siguiente.

```sh
./configurar-local.sh --solo-archivos
mkdir -p local/private
export WEBM_SQLITE_DEV="$PWD/local/test.db"
export WEBM_VAULT="$PWD/local/private"
export WEBM_CERT_KEY="$PWD/secrets/plataforma.key"
export WEBM_CERT="$PWD/secrets/plataforma.crt"
export WEBM_OTP_KEY_FILE="$PWD/secrets/otp.key"
export WEBM_URL=http://127.0.0.1:8000
export SMTP_HOST=127.0.0.1 SMTP_PORT=1025 SMTP_MODE=plain
python -m uvicorn webm.app:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

### Reportes de firmas

En **Reportes**, selecciona un usuario firmante y el rango **Desde / Hasta**.
El sistema consulta las firmas confirmadas dentro de la organización y muestra
la fecha de firma, el contrato y su estado actual. Usa **Imprimir / Guardar PDF**
para obtener una hoja A4 o guardarla como PDF desde el navegador.

El administrador consulta todos los firmantes de su organización; el gestor,
solo los contratos bajo su responsabilidad; el miembro, solo sus propias firmas.
Los firmantes externos sin cuenta no aparecen como usuarios seleccionables.
Se utiliza la fecha de confirmación de firma en UTC, sin modificar los contratos
ni sus registros de auditoría. Un contrato firmado que posteriormente se rechaza
o cancela permanece en el reporte como firma histórica.
