# Foliario

Aplicación para organizar contratos PDF, definir flujos secuenciales de firma manuscrita y emitir un PDF final con firma criptográfica de plataforma y un comprobante de auditoría.

## Inicio local en Windows con MySQL 8.4

Abre Docker Desktop en modo de contenedores Linux. Desde PowerShell, en la carpeta `web-m`, ejecuta:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\configurar-local.ps1
```

El script genera las credenciales en `.env` si el archivo aún no existe y levanta la aplicación. Docker genera el certificado de firma y la clave OTP en el volumen privado `webm-secrets`. Conserva `.env` y ese volumen para mantener el acceso a la base de datos y las llaves de la plataforma al reiniciar.

Abre [Foliario](https://localhost:8443) y [Mailpit](http://localhost:8025). Para consultar el estado, apagar la aplicación o exportar la CA de HTTPS local, usa los mismos archivos de Compose:

```powershell
docker compose -f compose.yaml -f compose.windows.yaml ps
docker compose -f compose.yaml -f compose.windows.yaml cp web:/data/caddy/pki/authorities/local/root.crt ./caddy-local.crt
docker compose -f compose.yaml -f compose.windows.yaml stop
```

## Inicio local en Linux con MySQL 8.4

Requisitos de la máquina anfitriona: Docker con Compose, OpenSSL y `setfacl` (paquete `acl` en Ubuntu o Debian). Ejecuta los comandos desde la carpeta `web-m`.

```sh
./configurar-local.sh
docker compose up --build -d
docker compose ps
```

Abre [Foliario](https://localhost:8443) y crea tu cuenta y una organización. El correo de este entorno se captura en [Mailpit](http://localhost:8025). Para que el navegador confíe en el HTTPS local, instala en tu equipo la CA de Caddy. Puedes exportarla con este comando y retirarla del almacén de confianza cuando termine la prueba.

```sh
docker compose cp web:/data/caddy/pki/authorities/local/root.crt ./caddy-local.crt
```

El certificado X.509 generado para el entorno local es autofirmado y corresponde a la firma del PDF, independientemente del certificado HTTPS. Un visor puede verificar la firma con el certificado de plataforma y mostrar que el emisor carece de confianza hasta que se configure en su almacén. El proyecto usa OpenSSL para verificar la firma CMS contra el certificado configurado antes de publicar el PDF.

## Correo de prueba

La instalación local envía invitaciones, avisos y códigos a [Mailpit](http://localhost:8025). Ahí aparecen incluso si el destinatario escrito es una cuenta de Gmail u Outlook. La bandeja de esa cuenta solo recibe mensajes cuando configuras un SMTP real, descrito más adelante. En Foliario, **Bandeja de prueba** abre Mailpit y cada operación indica si el servidor de correo aceptó el envío.

Para comprobarlo, invita a un integrante o inicia un flujo con un firmante externo. Abre el mensaje en Mailpit. En el acceso externo, pulsa **Enviar código** y vuelve a la bandeja para leer el OTP. Los enlaces locales se abren desde el equipo donde corre Foliario. El volumen de Mailpit conserva los mensajes nuevos entre reinicios y recreaciones del contenedor.

## Enviar correo a buzones reales

Si usas Gmail como remitente y tu cuenta admite contraseñas de aplicación, activa la verificación en dos pasos y genera una contraseña de aplicación. Añade estos valores a tu archivo `.env` local y conserva la configuración de MySQL que ya tiene.

```dotenv
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_MODE=starttls
SMTP_USER=tu-cuenta@gmail.com
SMTP_FROM="Foliario <tu-cuenta@gmail.com>"
SMTP_PASSWORD=contraseña_de_aplicacion_sin_espacios
```

Vuelve a ejecutar el script de arranque y emite una invitación nueva. El remitente autorizado se configura con `SMTP_USER` y `SMTP_FROM`. El destinatario se selecciona en Foliario. Si `WEBM_URL` apunta a `localhost`, el enlace del mensaje solo abre Foliario en la computadora que lo ejecuta. Para compañeros que firman desde sus propios equipos, consulta la sección de despliegue.

- [Contraseñas de aplicación de Google](https://support.google.com/accounts/answer/185833)
- [Configuración SMTP de Gmail](https://support.google.com/a/answer/176600)

## Recorrido de prueba

1. Registra una cuenta y crea una organización. Tu cuenta recibe el rol Administrador.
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

Para un respaldo consistente, detén el servicio de aplicación temporalmente y respalda el esquema y los datos de MySQL, el volumen privado y los secretos por separado. Conserva los permisos del volumen y de los archivos. Restaura primero en un entorno aislado y compara hashes mediante la vista de auditoría. Los objetos que quedaron privados tras un fallo deben cotejarse con las referencias vigentes e históricas antes de cualquier limpieza. Las metas de rendimiento, disponibilidad y recuperación requieren medición en el entorno de despliegue.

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
