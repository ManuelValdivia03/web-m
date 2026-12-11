"""Adaptador HTTP y composición de dependencias."""
from contextlib import asynccontextmanager
from pathlib import Path as FilePath
import logging
import os
import re
import sqlite3
from smtplib import SMTPResponseException
from typing import Annotated
from urllib.parse import unquote

from fastapi import BackgroundTasks, FastAPI, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.staticfiles import StaticFiles

from .accounts import Accounts
from .adapters import Mailer, Vault
from .contracts import Contracts
from .db import Database
from .documents import Documents
from .domain import MAX_ID, RuleError, clean, require
from .passwords import MAX_LENGTH, MIN_LENGTH
from .pdf import MAX_PDF, PdfSigner
from .reports import Reports

ROOT = FilePath(__file__).parent
log = logging.getLogger("webm")
ResourceId = Annotated[int, Path(ge=1, le=MAX_ID)]
PageNumber = Annotated[int, Query(ge=1, le=250)]
AuditSequence = Annotated[int, Query(ge=1, le=MAX_ID)]
AuditHash = Annotated[str, Query(pattern=r"^[a-fA-F0-9]{64}$")]
SignerId = Annotated[int, Query(ge=1, le=MAX_ID)]


def create_app(db=None, mailer=None, pdf=None, vault=None, otp_key=None):
    db = db or Database()
    mailer = mailer or Mailer()
    secure = mailer.public_url.startswith("https://")
    require(secure or mailer.public_url.startswith(("http://localhost:", "http://127.0.0.1:")),
            "Configura una URL HTTPS; HTTP solo se admite en desarrollo local.")
    vault = vault or Vault(os.getenv("WEBM_VAULT", "/data/private"))
    if otp_key is None:
        otp_key = bytes.fromhex(FilePath(os.environ["WEBM_OTP_KEY_FILE"]).read_text().strip())
    require(len(otp_key) >= 32, "Configura una clave OTP de al menos 32 bytes.")
    pdf = pdf or Documents(PdfSigner(os.environ["WEBM_CERT_KEY"], os.environ["WEBM_CERT"],
                                    (os.getenv("WEBM_CERT_PASSWORD") or "").encode() or None))
    accounts, contracts = Accounts(db, mailer, otp_key), Contracts(db, vault, pdf, mailer, otp_key)
    reports = Reports(db)

    @asynccontextmanager
    async def lifespan(_):
        if db.sqlite:
            await run_in_threadpool(db.init)
        else:
            def verify_database():
                with db.transaction(write=False) as tx:
                    tx.one("SELECT id_usuario FROM usuario LIMIT 1")
                    tx.one("SELECT hash_desafio FROM desafio_cuenta LIMIT 1")
                    tx.one("SELECT hash_desafio FROM desafio_recuperacion LIMIT 1")
            await run_in_threadpool(verify_database)
        try:
            yield
        finally:
            await run_in_threadpool(pdf.close)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.exception_handler(RuleError)
    async def rule_error(_, error):
        return JSONResponse({"error": str(error)}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, error):
        return JSONResponse({"error": "Revisa los datos de la solicitud."}, status_code=422)

    @app.exception_handler(sqlite3.IntegrityError)
    async def sqlite_conflict(_, error):
        return JSONResponse({"error": "Los datos cambiaron o ya existen. Vuelve a intentarlo."}, status_code=409)

    if not db.sqlite:
        from pymysql.err import IntegrityError, OperationalError

        @app.exception_handler(IntegrityError)
        async def mysql_conflict(_, error):
            return JSONResponse({"error": "Los datos cambiaron o ya existen. Vuelve a intentarlo."}, status_code=409)

        @app.exception_handler(OperationalError)
        async def mysql_unavailable(_, error):
            if error.args[0] in (1205, 1213):
                return JSONResponse({"error": "Hay otra operación en curso. Vuelve a intentarlo."}, status_code=409)
            log.error("Operación de base de datos no disponible (%s)", error.args[0])
            return JSONResponse({"error": "El servicio no está disponible temporalmente."}, status_code=503)

    @app.middleware("http")
    async def request_policy(request, call_next):
        origin = request.headers.get("origin")
        response = None
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and (
            request.headers.get("x-webm") != "1" or (origin and origin != mailer.public_url)
        ):
            response = JSONResponse({"error": "Solicitud de origen inválido."}, status_code=403)
        elif request.method in ("POST", "PUT", "PATCH", "DELETE"):
            media = request.headers.get("content-type", "").split(";")[0].strip().lower()
            pdf_route = (
                (request.method == "POST" and re.fullmatch(r"/api/organizaciones/\d+/contratos", request.url.path))
                or (request.method == "PUT" and re.fullmatch(r"/api/organizaciones/\d+/contratos/\d+/original", request.url.path))
            )
            if pdf_route and media not in ("application/pdf", "application/octet-stream"):
                response = JSONResponse({"error": "Envía el archivo como un PDF."}, status_code=415)
            elif not pdf_route and media not in ("", "application/json"):
                response = JSONResponse({"error": "Envía los datos como JSON."}, status_code=415)
            elif not pdf_route:
                # Starlette conserva la caché de body al entregar el request al router.
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 512_000:
                        response = JSONResponse({"error": "La solicitud es demasiado grande."}, status_code=413)
                        break
                    body.extend(chunk)
                if response is None:
                    if body and not media:
                        response = JSONResponse({"error": "Envía los datos como JSON."}, status_code=415)
                    else:
                        request._body = bytes(body)
        if response is None:
            response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' blob:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'; object-src 'none'",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        })
        if secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    def ip(request):
        return request.client.host if request.client else None

    def identity(request):
        return accounts.session(request.cookies.get("webm_sesion") or "")

    def guest(request):
        return request.cookies.get("webm_externo") or ""

    def cookie(response, key, token, age):
        response.set_cookie(key, token, max_age=age, httponly=True, secure=secure, samesite="strict", path="/")

    def send_notification(message):
        try:
            mailer.send(*message)
            return True
        except (OSError, ValueError) as error:
            code = error.smtp_code if isinstance(error, SMTPResponseException) else None
            log.warning("Correo pendiente de entrega SMTP (%s, código=%s).", type(error).__name__, code)
            return False

    def notice(*messages):
        results = [send_notification(message) for message in messages if message]
        sent = sum(results)
        failed = len(results) - sent
        return {
            "aviso": "El cambio se guardó, pero el servidor de correo no aceptó todos los mensajes." if failed else None,
            "correos": {"aceptados": sent, "fallidos": failed},
        }

    @app.get("/api/aplicacion")
    def app_settings():
        return {"correo_local": getattr(mailer, "local_mail", False),
                "contrasena_minima": MIN_LENGTH, "contrasena_maxima": MAX_LENGTH}

    def pdf_header(request, key, label):
        try:
            value = unquote(request.headers.get(key, ""), errors="strict")
        except UnicodeError:
            raise RuleError(f"{label}: valor inválido.") from None
        return clean(value, 255 if key == "x-pdf-filename" else 180, label)

    async def uploaded_pdf(request):
        name = pdf_header(request, "x-pdf-filename", "Nombre del archivo")
        require(name.lower().endswith(".pdf") and "/" not in name and chr(92) not in name,
                "Selecciona un archivo con extensión PDF.")
        result = bytearray()
        async for chunk in request.stream():
            require(len(result) + len(chunk) <= MAX_PDF, "El PDF supera el límite de 10 MB.", 413)
            result.extend(chunk)
        return bytes(result)

    def file_response(blob, purpose, page):
        if page:
            return Response(blob, media_type="image/png")
        filename = {"Original": "contrato-original.pdf", "Final": "contrato-firmado.pdf",
                    "AuditTrail": "comprobante-auditoria.pdf"}[purpose]
        return Response(blob, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    def send_account_code(result):
        challenge, message = result
        require(send_notification(message), "No se pudo enviar el código. Vuelve a intentarlo.", 503)
        return {"desafio": challenge, "correo": message[0]}

    @app.post("/api/cuenta/registro")
    def register(request: Request, data: dict):
        return send_account_code(accounts.register(data, ip(request)))

    @app.post("/api/cuenta/registro/verificar")
    def verify_registration(request: Request, response: Response, data: dict):
        cookie(response, "webm_sesion", accounts.verify_code(data, ip(request)), 43200)
        return {"ok": True}

    @app.post("/api/cuenta/sesion")
    def login(request: Request, response: Response, data: dict):
        cookie(response, "webm_sesion", accounts.login(data, ip(request)), 43200)
        return {"ok": True}

    @app.post("/api/cuenta/recuperacion")
    def request_recovery(request: Request, data: dict, tasks: BackgroundTasks):
        token, message = accounts.request_recovery(data, ip(request))
        if message:
            tasks.add_task(send_notification, message)
        return {"desafio": token}

    @app.post("/api/cuenta/recuperacion/verificar")
    def recover_password(request: Request, data: dict):
        accounts.recover_password(data, ip(request))
        return {"ok": True}

    @app.post("/api/cuenta/salir")
    def logout(request: Request, response: Response):
        if token := request.cookies.get("webm_sesion"):
            accounts.logout(token)
        response.delete_cookie("webm_sesion", path="/", secure=secure, httponly=True, samesite="strict")
        return {"ok": True}

    @app.get("/api/cuenta")
    def profile(request: Request):
        return accounts.profile(identity(request))

    @app.put("/api/cuenta")
    def save_profile(request: Request, data: dict):
        return accounts.profile(identity(request), data)

    @app.post("/api/cuenta/contrasena/codigo")
    def request_password_code(request: Request, data: dict):
        user = identity(request)
        return send_account_code(accounts.change_password(user, request.cookies["webm_sesion"], data))

    @app.put("/api/cuenta/contrasena")
    def change_password(request: Request, response: Response, data: dict):
        user = identity(request)
        token = accounts.verify_code(data, ip(request), user, request.cookies["webm_sesion"])
        cookie(response, "webm_sesion", token, 43200)
        return {"ok": True}

    @app.get("/api/organizaciones")
    def organization_list(request: Request):
        return accounts.organizations(identity(request))

    @app.post("/api/organizaciones")
    def new_organization(request: Request, data: dict):
        return {"id_organizacion": accounts.create_organization(identity(request), data)}

    @app.get("/api/organizaciones/{org}/integrantes")
    def members(request: Request, org: ResourceId):
        return accounts.members(identity(request), org)

    @app.put("/api/organizaciones/{org}/integrantes/{target}")
    def member(request: Request, org: ResourceId, target: ResourceId, data: dict):
        accounts.change_member(identity(request), org, target, data)
        return {"ok": True}

    @app.post("/api/organizaciones/{org}/invitaciones")
    def invite_member(request: Request, org: ResourceId, data: dict):
        return notice(accounts.membership_invitation(identity(request), org, data))

    @app.post("/api/membresia/contexto")
    def membership_invitation_context(data: dict):
        return accounts.membership_invitation_context(data)

    @app.post("/api/membresia/aceptar")
    def join(request: Request, data: dict):
        return {"id_organizacion": accounts.accept_membership(identity(request), data)}

    @app.get("/api/organizaciones/{org}/contratos")
    def list_contracts(request: Request, org: ResourceId):
        return contracts.list(org, identity(request))

    @app.get("/api/organizaciones/{org}/reportes/firmantes")
    def report_signers(request: Request, org: ResourceId):
        return reports.signers(org, identity(request))

    @app.get("/api/organizaciones/{org}/reportes/firmas")
    def signed_report(request: Request, org: ResourceId, usuario: SignerId, desde: str, hasta: str):
        return reports.signed(org, identity(request), usuario, desde, hasta)

    @app.post("/api/organizaciones/{org}/contratos")
    async def create_contract(request: Request, org: ResourceId):
        user = await run_in_threadpool(identity, request)
        blob = await uploaded_pdf(request)
        title = pdf_header(request, "x-title", "Título")
        return {"id_contrato": await run_in_threadpool(contracts.create, org, user, title, blob, ip(request))}

    @app.get("/api/organizaciones/{org}/contratos/{cid}")
    def detail(request: Request, org: ResourceId, cid: ResourceId):
        return contracts.detail(org, cid, identity(request), ip(request))

    @app.put("/api/organizaciones/{org}/contratos/{cid}")
    def draft(request: Request, org: ResourceId, cid: ResourceId, data: dict):
        return {"revision": contracts.update_draft(org, cid, identity(request), data, ip(request))}

    @app.put("/api/organizaciones/{org}/contratos/{cid}/original")
    async def replace(request: Request, org: ResourceId, cid: ResourceId):
        user = await run_in_threadpool(identity, request)
        blob = await uploaded_pdf(request)
        await run_in_threadpool(contracts.replace_original, org, cid, user, blob, ip(request))
        return {"ok": True}

    @app.get("/api/organizaciones/{org}/contratos/{cid}/documento/{purpose}")
    def document(request: Request, org: ResourceId, cid: ResourceId, purpose: str, pagina: PageNumber = None):
        blob = contracts.get_file(purpose, pagina, ip(request), org=org, contract_id=cid, user=identity(request))
        return file_response(blob, purpose, pagina)

    @app.get("/api/organizaciones/{org}/contratos/{cid}/auditoria")
    def audit(request: Request, org: ResourceId, cid: ResourceId, secuencia: AuditSequence = None, hash: AuditHash = None):
        return contracts.audit(org, cid, identity(request), secuencia, hash)

    @app.post("/api/organizaciones/{org}/contratos/{cid}/acciones/{action}")
    def action(request: Request, org: ResourceId, cid: ResourceId, action: str, data: dict):
        user, address = identity(request), ip(request)
        if action == "iniciar":
            return notice(contracts.start(org, cid, user, address))
        if action == "cancelar":
            contracts.cancel(org, cid, user, data, address)
        elif action == "reasignar":
            contracts.reassign(org, cid, user, data, address)
        elif action == "sucesor":
            return {"id_contrato": contracts.successor(org, cid, user, address)}
        elif action == "reenviar":
            return notice(contracts.resend(org, cid, user, data, address))
        elif action == "cerrar":
            return notice(*contracts.complete(org, cid, user))
        else:
            raise RuleError("Acción inexistente.", 404)
        return {"ok": True}

    def confirm(request, data, org=None, cid=None, user=None, external=None):
        contract, message, complete = contracts.sign(org, cid, user, external, data, ip(request))
        if not complete:
            return notice(message)
        try:
            return notice(*contracts.complete(contract["id_organizacion"], contract["id_contrato"]))
        except (RuleError, ValueError, OSError, RuntimeError) as error:
            log.error("Cierre pendiente de recuperación (%s)", type(error).__name__)
            return {"aviso": "La firma se guardó. La persona responsable puede reintentar el cierre."}

    @app.post("/api/organizaciones/{org}/contratos/{cid}/firmar")
    def sign(request: Request, org: ResourceId, cid: ResourceId, data: dict):
        return confirm(request, data, org, cid, identity(request))

    @app.post("/api/organizaciones/{org}/contratos/{cid}/rechazar")
    def reject(request: Request, org: ResourceId, cid: ResourceId, data: dict):
        return notice(contracts.reject(org, cid, identity(request), None, data, ip(request)))

    @app.post("/api/externo/codigo")
    def external_code(request: Request, data: dict):
        message = contracts.otp(data, ip(request))
        require(send_notification(message), "No se pudo enviar el código. Solicítalo de nuevo.", 503)
        return {"ok": True, "correos": {"aceptados": 1, "fallidos": 0}}

    @app.post("/api/externo/verificar")
    def external_verify(request: Request, response: Response, data: dict):
        cookie(response, "webm_externo", contracts.verify_otp(data, ip(request)), 1800)
        return {"ok": True}

    @app.get("/api/externo")
    def external_detail(request: Request):
        return contracts.guest_detail(guest(request), ip(request))

    @app.get("/api/externo/documento/{purpose}")
    def external_pdf(request: Request, purpose: str, pagina: PageNumber = None):
        return file_response(contracts.get_file(purpose, pagina, ip(request), guest_token=guest(request)), purpose, pagina)

    @app.post("/api/externo/firmar")
    def external_sign(request: Request, data: dict):
        return confirm(request, data, external=guest(request))

    @app.post("/api/externo/rechazar")
    def external_reject(request: Request, data: dict):
        return notice(contracts.reject(None, None, None, guest(request), data, ip(request)))

    @app.get("/")
    @app.get("/invitacion")
    @app.get("/externo")
    @app.get("/contratos/{org}/{cid}")
    def frontend():
        return FileResponse(ROOT / "templates" / "index.html")

    return app
