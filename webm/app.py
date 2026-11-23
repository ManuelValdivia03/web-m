"""Adaptador HTTP y composición de dependencias."""
from contextlib import asynccontextmanager
from pathlib import Path
import logging
import os
import re
import sqlite3
from smtplib import SMTPResponseException
from urllib.parse import unquote

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.staticfiles import StaticFiles

from .accounts import Accounts
from .adapters import Mailer, Vault
from .contracts import Contracts
from .db import Database
from .documents import Documents
from .domain import RuleError, require
from .pdf import MAX_PDF, PdfSigner

ROOT = Path(__file__).parent
log = logging.getLogger("webm")


def create_app(db=None, mailer=None, pdf=None, vault=None, otp_key=None):
    db = db or Database()
    mailer = mailer or Mailer()
    secure = mailer.public_url.startswith("https://")
    require(secure or mailer.public_url.startswith(("http://localhost:", "http://127.0.0.1:")),
            "Configura una URL HTTPS; HTTP solo se admite en desarrollo local.")
    vault = vault or Vault(os.getenv("WEBM_VAULT", "/data/private"))
    if otp_key is None:
        otp_key = bytes.fromhex(Path(os.environ["WEBM_OTP_KEY_FILE"]).read_text().strip())
    require(len(otp_key) >= 32, "Configura una clave OTP de al menos 32 bytes.")
    pdf = pdf or Documents(PdfSigner(os.environ["WEBM_CERT_KEY"], os.environ["WEBM_CERT"],
                                    (os.getenv("WEBM_CERT_PASSWORD") or "").encode() or None))
    accounts, contracts = Accounts(db, mailer), Contracts(db, vault, pdf, mailer, otp_key)

    @asynccontextmanager
    async def lifespan(_):
        if db.sqlite:
            await run_in_threadpool(db.init)
        else:
            def verify_database():
                with db.transaction(write=False) as tx:
                    tx.one("SELECT id_usuario FROM usuario LIMIT 1")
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
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and (
            request.headers.get("x-webm") != "1" or (origin and origin != mailer.public_url)
        ):
            response = JSONResponse({"error": "Solicitud de origen inválido."}, status_code=403)
        else:
            media = request.headers.get("content-type", "").split(";")[0].lower()
            raw_pdf = media in ("application/pdf", "application/octet-stream") and (
                (request.method == "POST" and re.fullmatch(r"/api/organizaciones/\d+/contratos", request.url.path))
                or (request.method == "PUT" and re.fullmatch(r"/api/organizaciones/\d+/contratos/\d+/original", request.url.path))
            )
            if request.method in ("POST", "PUT", "PATCH", "DELETE") and not raw_pdf:
                # Starlette conserva la caché de body al entregar el request al router.
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 512_000:
                        return JSONResponse({"error": "La solicitud es demasiado grande."}, status_code=413)
                    body.extend(chunk)
                request._body = bytes(body)
            response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' blob:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'; object-src 'none'",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        })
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
        return {"correo_local": getattr(mailer, "local_mail", False)}

    async def uploaded_pdf(request):
        content_type = request.headers.get("content-type", "").split(";")[0].lower()
        name = unquote(request.headers.get("x-pdf-filename", ""))
        require(content_type in ("application/pdf", "application/octet-stream") and name.lower().endswith(".pdf"),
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

    @app.post("/api/cuenta/registro")
    def register(request: Request, response: Response, data: dict):
        cookie(response, "webm_sesion", accounts.register(data, ip(request)), 43200)
        return {"ok": True}

    @app.post("/api/cuenta/sesion")
    def login(request: Request, response: Response, data: dict):
        cookie(response, "webm_sesion", accounts.login(data, ip(request)), 43200)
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

    @app.get("/api/organizaciones")
    def organization_list(request: Request):
        return accounts.organizations(identity(request))

    @app.post("/api/organizaciones")
    def new_organization(request: Request, data: dict):
        return {"id_organizacion": accounts.create_organization(identity(request), data)}

    @app.get("/api/organizaciones/{org}/integrantes")
    def members(request: Request, org: int):
        return accounts.members(identity(request), org)

    @app.put("/api/organizaciones/{org}/integrantes/{target}")
    def member(request: Request, org: int, target: int, data: dict):
        accounts.change_member(identity(request), org, target, data)
        return {"ok": True}

    @app.post("/api/organizaciones/{org}/invitaciones")
    def invite_member(request: Request, org: int, data: dict):
        return notice(accounts.membership_invitation(identity(request), org, data))

    @app.post("/api/membresia/contexto")
    def membership_invitation_context(data: dict):
        return accounts.membership_invitation_context(data)

    @app.post("/api/membresia/aceptar")
    def join(request: Request, data: dict):
        return {"id_organizacion": accounts.accept_membership(identity(request), data)}

    @app.get("/api/organizaciones/{org}/contratos")
    def list_contracts(request: Request, org: int):
        return contracts.list(org, identity(request))

    @app.post("/api/organizaciones/{org}/contratos")
    async def create_contract(request: Request, org: int):
        user = await run_in_threadpool(identity, request)
        blob = await uploaded_pdf(request)
        title = unquote(request.headers.get("x-title", ""))
        return {"id_contrato": await run_in_threadpool(contracts.create, org, user, title, blob, ip(request))}

    @app.get("/api/organizaciones/{org}/contratos/{cid}")
    def detail(request: Request, org: int, cid: int):
        return contracts.detail(org, cid, identity(request), ip(request))

    @app.put("/api/organizaciones/{org}/contratos/{cid}")
    def draft(request: Request, org: int, cid: int, data: dict):
        return {"revision": contracts.update_draft(org, cid, identity(request), data, ip(request))}

    @app.put("/api/organizaciones/{org}/contratos/{cid}/original")
    async def replace(request: Request, org: int, cid: int):
        user = await run_in_threadpool(identity, request)
        blob = await uploaded_pdf(request)
        await run_in_threadpool(contracts.replace_original, org, cid, user, blob, ip(request))
        return {"ok": True}

    @app.get("/api/organizaciones/{org}/contratos/{cid}/documento/{purpose}")
    def document(request: Request, org: int, cid: int, purpose: str, pagina: int | None = None):
        blob = contracts.get_file(purpose, pagina, ip(request), org=org, contract_id=cid, user=identity(request))
        return file_response(blob, purpose, pagina)

    @app.get("/api/organizaciones/{org}/contratos/{cid}/auditoria")
    def audit(request: Request, org: int, cid: int, secuencia: int | None = None, hash: str | None = None):
        return contracts.audit(org, cid, identity(request), secuencia, hash)

    @app.post("/api/organizaciones/{org}/contratos/{cid}/acciones/{action}")
    def action(request: Request, org: int, cid: int, action: str, data: dict):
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
    def sign(request: Request, org: int, cid: int, data: dict):
        return confirm(request, data, org, cid, identity(request))

    @app.post("/api/organizaciones/{org}/contratos/{cid}/rechazar")
    def reject(request: Request, org: int, cid: int, data: dict):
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
    def external_pdf(request: Request, purpose: str, pagina: int | None = None):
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
    def frontend(org: int | None = None, cid: int | None = None):
        return FileResponse(ROOT / "templates" / "index.html")

    return app
