"""Verificación funcional en un esquema descartable."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from smtplib import SMTPDataError
from tempfile import TemporaryDirectory
from threading import Event
import os
import re
import shutil
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

import fitz
from fastapi.testclient import TestClient

from webm.adapters import Vault, password_key, token_hash
from webm.app import create_app
from webm.db import Database
from webm.documents import Documents
from webm.domain import now
from webm.pdf import PdfSigner


PASSWORD = "Acceso de prueba 2026"
STROKES = [[[.08, .7], [.2, .15], [.45, .56], [.7, .22], [.93, .5]]]
HEADERS = {"X-WebM": "1"}
ROUTES = "/api/organizaciones"


class TestMail:
    public_url = "http://localhost:8000"

    def __init__(self):
        self.messages = []

    def link(self, path, token=None):
        return self.public_url + path + ("#" + token if token else "")

    def send(self, to, title, body):
        self.messages.append((to, title, body))

    def latest_token(self, address):
        return next(body.rsplit("#", 1)[1] for to, _, body in reversed(self.messages)
                    if to == address and "#" in body)

    def latest_otp(self, address):
        return next(re.search(r"\b\d{6}\b", body).group(0)
                    for to, title, body in reversed(self.messages) if to == address and "Código" in title)


class Workflow(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        if os.getenv("WEBM_TEST_MYSQL"):
            os.environ.pop("WEBM_SQLITE_DEV", None)
            self.assertTrue(os.environ["MYSQL_DATABASE"].startswith("webm_test"))
        else:
            os.environ["WEBM_SQLITE_DEV"] = str(self.path / "test.db")
            self.addCleanup(os.environ.pop, "WEBM_SQLITE_DEV", None)
        self.db = Database()
        self.mail = TestMail()
        key, cert = (self.path / name for name in ("key", "cert"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=WEBM Pruebas", "-keyout", key, "-out", cert],
                       capture_output=True, check=True)
        self.docs = Documents(PdfSigner(key, cert))
        self.app = create_app(self.db, self.mail, self.docs, Vault(self.path / "files"), bytes(range(32)))
        self.suffix = uuid4().hex[:10]
        self.test_ip = "2001:db8:" + ":".join(self.suffix[i:i+4] for i in range(0,10,4)) + "::1"
        self.admin = self.client()
        self.admin.__enter__()
        self.addCleanup(self.admin.__exit__, None, None, None)
        with fitz.open() as pdf:
            page = pdf.new_page(width=600, height=440)
            page.insert_text((80, 90), "Documento de prueba")
            page.set_cropbox(fitz.Rect(20, 15, 580, 400))
            page.set_rotation(90)
            self.pdf = pdf.tobytes()

    def client(self, cookies=None):
        return TestClient(self.app, headers=HEADERS, base_url=self.mail.public_url,
                          client=(self.test_ip, 35000), cookies=cookies)

    def success(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def new_user(self, name, client=None):
        client = client or self.client()
        address = name.lower() + self.suffix + "@example.test"
        self.register_user(client, {"nombre": name, "correo": address, "contrasena": PASSWORD})
        return client, address, self.success(client.get("/api/cuenta"))["id_usuario"]

    def register_user(self, client, payload):
        result = self.success(client.post("/api/cuenta/registro", json=payload))
        self.success(client.post("/api/cuenta/registro/verificar", json={
            "desafio": result["desafio"], "codigo": self.mail.latest_otp(payload["correo"])}))

    def upload(self, org):
        return self.success(self.admin.post(f"{ROUTES}/{org}/contratos", content=self.pdf, headers={
            "Content-Type": "application/pdf", "X-Pdf-Filename": "contrato.pdf", "X-Title": "Orden de servicio"}))["id_contrato"]

    def create_org(self, client, title):
        return self.success(client.post(ROUTES, json={"nombre": title}))["id_organizacion"]

    def configure(self, path, people):
        self.assertEqual(self.admin.post(path + "/acciones/iniciar", json={}).status_code, 422)
        fields = [dict(tipo="Firma", pagina=1, x=62, y=55+index*53, ancho=140, alto=45, participante=p["clave"])
                  for index,p in enumerate(people)]
        fields.append(dict(tipo="Texto", pagina=1, x=62, y=220, ancho=140, alto=35, valor_configurado="Firma de validación"))
        detail = self.success(self.admin.get(path))
        self.assertEqual(detail["paginas"], [[385, 560]])
        self.success(self.admin.put(path, json={"titulo":"Contrato de prueba", "participantes":people, "campos":fields,
                     "original_sha256":detail["documentos"]["Original"], "revision":detail["contrato"]["revision"]}))
        self.success(self.admin.post(path + "/acciones/iniciar", json={}))

    def authenticate_guest(self, address, token=None, check_retry=False):
        guest = self.client()
        token = token or self.mail.latest_token(address)
        self.assertEqual(guest.get("/api/externo").status_code, 401)
        self.success(guest.post("/api/externo/codigo", json={"token":token}))
        otp = self.mail.latest_otp(address)
        if check_retry:
            self.assertEqual(guest.post("/api/externo/verificar", json={
                "token":token, "codigo":"999999" if otp != "999999" else "000000"}).status_code, 401)
        self.success(guest.post("/api/externo/verificar", json={"token":token,"codigo":otp}))
        self.assertEqual(guest.post("/api/externo/verificar", json={"token":token,"codigo":otp}).status_code, 409)
        return guest

    def test_membership_email_reports_acceptance_and_failure(self):
        self.new_user("Correo", self.admin)
        org = self.create_org(self.admin, "Pruebas de notificaciones")
        endpoint = f"{ROUTES}/{org}/invitaciones"
        payload = {"correo": "equipo@example.test", "rol": "Miembro"}
        with patch.object(self.mail, "send", side_effect=SMTPDataError(450, b"Temporary failure")):
            result = self.success(self.admin.post(endpoint, json=payload))
        self.assertEqual(result["correos"], {"aceptados": 0, "fallidos": 1})
        self.assertIn("El cambio se guardó", result["aviso"])
        result = self.success(self.admin.post(endpoint, json=payload))
        self.assertEqual(result["correos"], {"aceptados": 1, "fallidos": 0})
        self.assertIsNone(result["aviso"])
        self.assertTrue(self.mail.latest_token(payload["correo"]))

    def test_password_policy_and_session_rotation(self):
        address = f"credenciales{self.suffix}@example.test"
        register = "/api/cuenta/registro"
        login = "/api/cuenta/sesion"
        change = "/api/cuenta/contrasena"
        user = {"nombre": "Contrato de Prueba", "correo": address}
        for invalid in ("abcde12345abcd", "passwordpassword", "contrato de prueba", "x" * 129):
            with self.subTest(invalid=invalid):
                failed = self.admin.post(register, json=user | {"contrasena": invalid})
                self.assertEqual(failed.status_code, 422, failed.text)

        passphrase = "café sobre mesa de madera"
        self.register_user(self.admin, user | {"contrasena": passphrase})
        uid = self.success(self.admin.get("/api/cuenta"))["id_usuario"]
        session = self.client()
        self.success(session.post(login, json={"correo": address, "contrasena": passphrase.replace("é", "e\u0301")}))
        with self.db.transaction() as tx:
            legacy = "antigua-clave"
            salt = bytes(16)
            saved = f"scrypt${salt.hex()}${password_key(legacy, salt).hex()}"
            tx.execute("UPDATE usuario SET credencial_autenticacion=? WHERE id_usuario=?", (saved, uid))
        self.success(session.post(login, json={"correo": address, "contrasena": legacy}))
        replacement = "estrellas " + "🌟" * 118
        request_code = change + "/codigo"
        self.assertEqual(self.admin.post(request_code, json={"actual": "equivocada", "nueva": replacement}).status_code, 403)
        self.assertEqual(self.admin.post(request_code, json={"actual": legacy, "nueva": "passwordpassword"}).status_code, 422)
        old_cookie = self.admin.cookies.get("webm_sesion")
        result = self.success(self.admin.post(request_code, json={"actual": legacy, "nueva": replacement}))
        otp = self.mail.latest_otp(address)
        confirmation = {"desafio": result["desafio"], "codigo": otp}
        self.assertEqual(session.put(change, json=confirmation).status_code, 409)
        self.assertEqual(self.admin.put(change, json=confirmation | {
            "codigo": "999999" if otp != "999999" else "000000"}).status_code, 401)
        self.success(session.post(login, json={"correo": address, "contrasena": legacy}))
        self.success(self.admin.put(change, json=confirmation))
        self.assertEqual(self.admin.put(change, json=confirmation).status_code, 409)
        self.assertNotEqual(self.admin.cookies.get("webm_sesion"), old_cookie)
        self.assertEqual(self.success(self.admin.get("/api/cuenta"))["id_usuario"], uid)
        self.assertEqual(session.get("/api/cuenta").status_code, 401)
        self.assertEqual(session.post(login, json={"correo": address, "contrasena": legacy}).status_code, 401)
        self.success(session.post(login, json={"correo": address, "contrasena": replacement}))
        profile = {"nombre": user["nombre"], "correo": f"nuevo{self.suffix}@example.test"}
        for _ in range(2):
            self.assertEqual(self.admin.put("/api/cuenta", json=profile | {"contrasena": legacy}).status_code, 403)
        self.assertEqual(self.admin.post(request_code, json={"actual": replacement, "nueva": passphrase}).status_code, 429)

    def test_registration_code_required_expires_and_cannot_be_reused(self):
        address = f"registro{self.suffix}@example.test"
        register = "/api/cuenta/registro"
        verify = register + "/verificar"
        account = {"nombre": "Registro académico", "correo": address, "contrasena": PASSWORD}
        with patch.object(self.mail, "send", side_effect=SMTPDataError(450, b"Temporary failure")):
            self.assertEqual(self.admin.post(register, json=account).status_code, 503)
        pending = self.success(self.admin.post(register, json=account))
        code = self.mail.latest_otp(address)
        confirmation = {"desafio": pending["desafio"], "codigo": code}
        self.assertEqual(self.admin.get("/api/cuenta").status_code, 401)
        self.assertEqual(self.admin.post("/api/cuenta/sesion", json=account).status_code, 401)
        wrong_code = "999999" if code != "999999" else "000000"
        self.assertEqual(self.admin.post(verify, json=confirmation | {"codigo": wrong_code}).status_code, 401)
        with self.db.transaction() as tx:
            tx.execute("UPDATE desafio_cuenta SET fecha_expiracion=? WHERE hash_desafio=?",
                       (now() - timedelta(seconds=1), token_hash(pending["desafio"])))
        self.assertEqual(self.admin.post(verify, json=confirmation).status_code, 409)
        pending = self.success(self.admin.post(register, json=account))
        confirmation = {"desafio": pending["desafio"], "codigo": self.mail.latest_otp(address)}
        self.success(self.admin.post(verify, json=confirmation))
        self.assertEqual(self.success(self.admin.get("/api/cuenta"))["correo_electronico"], address)
        self.assertEqual(self.admin.post(verify, json=confirmation).status_code, 409)

    def test_recover_password_from_login(self):
        active, address, uid = self.new_user("Recuperar", self.admin)
        anonymous = self.client()
        request = "/api/cuenta/recuperacion"
        verify = request + "/verificar"
        login = "/api/cuenta/sesion"
        replacement = "Una contraseña recuperada"

        message_count = len(self.mail.messages)
        missing = self.success(anonymous.post(request, json={"correo": f"ausente{self.suffix}@example.test"}))
        self.assertEqual(len(self.mail.messages), message_count)
        first = self.success(anonymous.post(request, json={"correo": address}))
        first_code = self.mail.latest_otp(address)
        self.assertEqual(first.keys(), missing.keys())
        second = self.success(anonymous.post(request, json={"correo": address}))
        code = self.mail.latest_otp(address)
        confirmation = {"desafio": second["desafio"], "codigo": code, "nueva": replacement}
        for _ in range(2):
            wrong = confirmation | {"codigo": "999999" if code != "999999" else "000000"}
            self.assertEqual(anonymous.post(verify, json=wrong).status_code, 401)
        self.assertEqual(anonymous.post(verify, json=confirmation | {"nueva": "corta"}).status_code, 422)
        self.assertEqual(self.success(active.get("/api/cuenta"))["id_usuario"], uid)

        self.success(anonymous.post(verify, json=confirmation))
        self.assertEqual(anonymous.get("/api/cuenta").status_code, 401)
        self.assertEqual(active.get("/api/cuenta").status_code, 401)
        self.assertEqual(anonymous.post(verify, json=confirmation).status_code, 409)
        self.assertEqual(anonymous.post(verify, json=confirmation | {
            "desafio": first["desafio"], "codigo": first_code}).status_code, 409)
        self.assertEqual(anonymous.post(login, json={"correo": address, "contrasena": PASSWORD}).status_code, 401)
        self.success(anonymous.post(login, json={"correo": address, "contrasena": replacement}))

    def test_input_validation(self):
        _, _, uid = self.new_user("Entradas", self.admin)
        org = self.create_org(self.admin, "Validación")
        cid = self.upload(org)
        path = f"{ROUTES}/{org}/contratos/{cid}"
        self.assertEqual(self.admin.put(f"{ROUTES}/{org}/integrantes/{uid}", json={}).status_code, 422)
        self.assertEqual(self.admin.post(ROUTES, json={"nombre": "Empresa\nNueva"}).status_code, 422)
        self.assertEqual(self.admin.get(f"{ROUTES}/0/contratos").status_code, 422)
        self.assertEqual(self.admin.get(path + "/documento/Original?pagina=0").status_code, 422)
        self.assertEqual(self.admin.get(path + "/auditoria?secuencia=0").status_code, 422)
        self.assertEqual(self.admin.post(path + "/acciones/reasignar", json={"id_usuario": True}).status_code, 422)
        self.assertEqual(self.admin.post(path + "/acciones/reenviar", json={"id_participante": 1.0}).status_code, 422)
        self.assertEqual(self.admin.post(ROUTES, content=b"{}", headers={"Content-Type":"text/plain"}).status_code, 415)
        self.assertEqual(self.admin.post(ROUTES, json={"nombre": "Prueba"}, headers={
            "Origin":"https://otro.example.test"}).status_code, 403)
        self.assertEqual(self.admin.post(f"{ROUTES}/{org}/contratos", content=self.pdf,
            headers={"Content-Type": "text/plain"}).status_code, 415)

    def test_sequential_external_delivery_and_audit(self):
        _, creator_address, creator = self.new_user("Irene", self.admin)
        member, address, uid = self.new_user("Manuel")
        outsider, _, _ = self.new_user("Foraneo")
        org = self.create_org(self.admin, "Organización de prueba")
        other_org = self.create_org(outsider, "Otro tenant")
        self.assertEqual(self.admin.put(f"{ROUTES}/{org}/integrantes/{creator}", json={"rol":None}).status_code, 409)
        self.success(self.admin.post(f"{ROUTES}/{org}/invitaciones", json={"correo":address,"rol":"Miembro"}))
        invite = self.mail.latest_token(address)
        context = "/api/membresia/contexto"
        self.assertEqual(self.client().post(context, json={"token":"x" * 43}).status_code, 404)
        self.assertEqual(self.success(self.client().post(context, json={"token":invite})),
                         {"correo":address, "organizacion":"Organización de prueba"})
        self.assertEqual(outsider.post("/api/membresia/aceptar",json={"token":invite}).status_code, 403)
        self.success(member.post("/api/membresia/aceptar", json={"token":invite}))
        self.assertEqual(self.client().post(context, json={"token":invite}).status_code, 404)
        cid = self.upload(org)
        path = f"{ROUTES}/{org}/contratos/{cid}"
        self.assertEqual(outsider.get(path).status_code, 404)
        self.assertEqual(outsider.get(f"{ROUTES}/{other_org}/contratos/{cid}/documento/Original?pagina=1").status_code, 404)
        guest_address = "externo" + self.suffix + "@example.test"
        self.configure(path, [
            dict(clave="1",tipo_participante="Interno",id_usuario=uid),
            dict(clave="2",tipo_participante="Externo",nombre="Firmante externo",correo_electronico=guest_address),
        ])
        listing = f"{ROUTES}/{org}/contratos"
        self.assertEqual(outsider.get(listing).status_code, 404)
        self.assertFalse(self.success(self.admin.get(listing))[0]["es_mi_turno"])
        self.assertTrue(self.success(member.get(listing))[0]["es_mi_turno"])
        self.assertEqual(self.admin.post(path + "/firmar",json={"confirmado":True,"trazos":STROKES}).status_code, 403)
        self.assertEqual(member.post(path + "/acciones/cancelar",json={"confirmado":True}).status_code, 403)
        self.assertEqual(self.admin.put(path, json={"titulo":"Cambio","participantes":[],"campos":[]}).status_code, 409)
        self.assertTrue(member.get(path + "/documento/Original?pagina=1").content.startswith(b"\x89PNG"))
        self.assertFalse(any(m[0]==guest_address for m in self.mail.messages))
        resend_creator = {"destino":"creador"}
        self.assertEqual(self.admin.post(path + "/acciones/reenviar", json=resend_creator).status_code, 409)
        token = member.cookies.get("webm_sesion")
        def try_sign(_):
            client = self.client(cookies={"webm_sesion":token})
            return client.post(path + "/firmar",json={"confirmado":True,"trazos":STROKES}).status_code
        with ThreadPoolExecutor(2) as team:
            self.assertEqual(sorted(team.map(try_sign, range(2))), [200,403])
        self.assertFalse(self.success(member.get(listing))[0]["es_mi_turno"])
        first = self.mail.latest_token(guest_address)
        self.success(self.admin.post(path + "/acciones/reenviar", json={}))
        guest = self.authenticate_guest(guest_address, check_retry=True)
        self.assertEqual(guest.post("/api/externo/codigo",json={"token":first}).status_code, 401)
        payload = self.success(guest.get("/api/externo"))
        self.assertEqual(len(payload["participantes"]), 1)
        self.assertEqual(payload["propio"],payload["turno"])
        self.success(guest.post("/api/externo/firmar",json={"confirmado":True,"trazos":STROKES}))
        self.assertEqual(guest.get("/api/externo").status_code, 401)
        self.assertEqual(self.success(self.admin.get(path))["contrato"]["estado"], "Completado")
        self.assertEqual(member.post(path + "/acciones/reenviar", json=resend_creator).status_code, 403)
        self.assertEqual(self.success(self.admin.post(path + "/acciones/reenviar", json=resend_creator))["correos"],
                         {"aceptados": 1, "fallidos": 0})
        self.assertEqual(self.mail.messages[-1][:2], (creator_address, "El contrato se completó"))
        delivery = self.authenticate_guest(guest_address)
        self.assertEqual(delivery.get("/api/externo/documento/Original?pagina=1").status_code, 403)
        audit = self.success(self.admin.get(path + "/auditoria"))
        self.assertTrue(audit["cadena_integra"])
        self.assertEqual(len([e for e in audit["eventos"] if e["tipo_evento"] == "ReenvioAvisoCreador"]), 1)
        self.assertEqual(len([e for e in audit["eventos"] if e["tipo_evento"]=="FirmaConfirmada"]),2)
        self.assertFalse(self.success(member.get(path + "/auditoria"))["completa"])
        anchor = audit["corte"]
        self.assertTrue(self.success(self.admin.get(path + "/auditoria", params={
            "secuencia":anchor["secuencia"], "hash":anchor["hash"]}))["cadena_integra"])
        self.assertFalse(self.success(self.admin.get(path + "/auditoria", params={
            "secuencia":anchor["secuencia"], "hash":"1"*64}))["cadena_integra"])
        signed = delivery.get("/api/externo/documento/Final")
        trail = delivery.get("/api/externo/documento/AuditTrail")
        self.assertEqual(signed.status_code, 200)
        self.assertEqual(trail.status_code, 200)
        with fitz.open(stream=signed.content) as file:
            self.assertIn("Firma de validación", file[0].get_text())
            self.assertEqual(len(file[0].get_images()), 2)
        with fitz.open(stream=trail.content) as file:
            self.assertIn(anchor["hash"], "".join(page.get_text() for page in file))
        if shutil.which("pdfsig"):
            final = self.path / "signed.pdf"
            final.write_bytes(signed.content)
            inspected = subprocess.run(["pdfsig",final], capture_output=True, text=True, check=True)
            self.assertIn("Signature is Valid", inspected.stdout)
        with self.assertRaises(Exception):
            with self.db.transaction() as tx:
                tx.execute("UPDATE evento_auditoria SET tipo_evento='alterado' WHERE id_contrato=?", (cid,))
        with self.db.transaction(write=False) as tx:
            original = tx.one("SELECT referencia_archivo FROM documento_pdf WHERE id_contrato=? AND finalidad='Original'", cid)
        (self.path / "files" / original["referencia_archivo"]).unlink()
        for authorized in (self.admin, member):
            completed = self.success(authorized.get(path))
            self.assertEqual(completed["contrato"]["estado"], "Completado")
            self.assertEqual(completed["paginas"], [])
            self.assertEqual(set(completed["documentos"]), {"Final", "AuditTrail"})
            self.assertEqual(authorized.get(path + "/documento/Final").content, signed.content)
        self.assertFalse(self.success(self.admin.get(path + "/auditoria"))["archivos"]["Original"])
        self.success(member.post("/api/cuenta/salir"))
        self.assertEqual(member.get(path).status_code, 401)

    def test_rejection_successor_and_recovery(self):
        _, creator_address, uid = self.new_user("Auditoria", self.admin)
        org = self.create_org(self.admin, "Pruebas de cierre")
        cid = self.upload(org)
        path = f"{ROUTES}/{org}/contratos/{cid}"
        self.configure(path, [dict(clave="1",tipo_participante="Interno",id_usuario=uid)])
        with patch.object(self.mail, "send", side_effect=SMTPDataError(450, b"Temporary failure")):
            result = self.success(self.admin.post(path + "/rechazar", json={
                "confirmado":True,"motivo":"Actualizar cláusula"}))
        self.assertEqual(result["correos"], {"aceptados": 0, "fallidos": 1})
        self.assertEqual(self.success(self.admin.get(path))["contrato"]["estado"], "Rechazado")
        self.assertEqual(self.success(self.admin.post(path + "/acciones/reenviar", json={"destino":"creador"}))["correos"],
                         {"aceptados": 1, "fallidos": 0})
        self.assertEqual(self.mail.messages[-1][:2], (creator_address, "Un participante rechazó el contrato"))
        self.assertEqual(self.admin.post(path + "/firmar",json={"confirmado":True,"trazos":STROKES}).status_code, 403)
        successor = self.success(self.admin.post(path+"/acciones/sucesor",json={}))["id_contrato"]
        self.assertEqual(self.admin.post(path+"/acciones/sucesor",json={}).status_code,409)
        new_path = f"{ROUTES}/{org}/contratos/{successor}"
        draft = self.success(self.admin.get(new_path))
        self.assertEqual(draft["contrato"]["id_contrato_anterior"], cid)
        self.assertEqual(draft["participantes"][0]["estado_participacion"], "Pendiente")
        self.success(self.admin.post(new_path+"/acciones/iniciar",json={}))
        signer = self.docs.sign
        def unavailable(_):
            raise OSError("fallo simulado")
        self.docs.sign = unavailable
        result = self.success(self.admin.post(new_path+"/firmar",json={"confirmado":True,"trazos":STROKES}))
        self.assertTrue(result["aviso"])
        pending = self.success(self.admin.get(new_path))
        self.assertEqual(pending["contrato"]["estado"],"EnProceso")
        self.assertIsNone(pending["turno"])
        self.assertEqual(self.admin.get(new_path+"/documento/Final").status_code,404)
        self.docs.sign = signer
        self.success(self.admin.post(new_path+"/acciones/cerrar",json={}))
        self.success(self.admin.post(new_path+"/acciones/cerrar",json={}))
        history = self.success(self.admin.get(new_path+"/auditoria"))["eventos"]
        self.assertEqual(len([r for r in history if r["tipo_evento"]=="Finalizacion"]),1)


    def test_cancellation_during_generation_and_membership_changes(self):
        _, _, owner = self.new_user("Creador", self.admin)
        gestor, gestor_email, gid = self.new_user("Gestor")
        peer, peer_email, _ = self.new_user("Par")
        org = self.create_org(self.admin, "Concurrencia")
        for client, address, role in [(gestor, gestor_email, "GestorContratos"), (peer, peer_email, "Administrador")]:
            self.success(self.admin.post(f"{ROUTES}/{org}/invitaciones", json={"correo":address,"rol":role}))
            self.success(client.post("/api/membresia/aceptar", json={"token":self.mail.latest_token(address)}))
        cid = self.upload(org)
        path = f"{ROUTES}/{org}/contratos/{cid}"
        self.assertEqual(gestor.get(path).status_code,404)
        self.success(peer.post(path+"/acciones/reasignar",json={"id_usuario":gid}))
        self.assertTrue(self.success(gestor.get(path))["gestiona"])
        self.configure(path,[dict(clave="1",tipo_participante="Interno",id_usuario=owner)])
        started, proceed = Event(), Event()
        signer = self.docs.sign
        def paused(blob):
            started.set()
            if not proceed.wait(10):
                raise RuntimeError("La prueba no liberó el cierre")
            return signer(blob)
        self.docs.sign = paused
        try:
            with ThreadPoolExecutor(1) as executor:
                signing = executor.submit(self.admin.post,path+"/firmar",json={"confirmado":True,"trazos":STROKES})
                try:
                    self.assertTrue(started.wait(8))
                    self.success(peer.put(f"{ROUTES}/{org}/integrantes/{gid}",json={"rol":None}))
                    self.assertEqual(gestor.get(path).status_code,404)
                    self.success(peer.post(path+"/acciones/cancelar",json={"confirmado":True}))
                finally:
                    proceed.set()
                self.success(signing.result(timeout=15))
        finally:
            self.docs.sign = signer
        self.assertEqual(self.success(peer.get(path))["contrato"]["estado"],"Cancelado")
        self.assertEqual(peer.get(path+"/documento/Final").status_code,404)
        self.assertEqual(peer.post(path+"/acciones/sucesor",json={}).status_code,409)
        self.assertEqual(len([e for e in self.success(peer.get(path+"/auditoria"))["eventos"] if
                              e["tipo_evento"]=="FirmaConfirmada"]),1)



    def test_reports_signed_by_user_dates_permissions_and_print_data(self):
        self.new_user("AdminReport", self.admin)
        member, address, member_id = self.new_user("FirmanteReporte")
        manager, manager_address, manager_id = self.new_user("GestorReporte")
        foreign, _, _ = self.new_user("SinAccesoReporte")
        org = self.create_org(self.admin, "Reportes internos")
        other_org = self.create_org(foreign, "Organización ajena")
        for client, mail, role in [(member, address, "Miembro"),
                                   (manager, manager_address, "GestorContratos")]:
            self.success(self.admin.post(f"{ROUTES}/{org}/invitaciones",
                                         json={"correo":mail,"rol":role}))
            self.success(client.post("/api/membresia/aceptar",
                                     json={"token":self.mail.latest_token(mail)}))

        first = self.upload(org)
        second = self.upload(org)
        first_path = f"{ROUTES}/{org}/contratos/{first}"
        second_path = f"{ROUTES}/{org}/contratos/{second}"
        self.success(self.admin.post(second_path + "/acciones/reasignar",
                                     json={"id_usuario":manager_id}))
        for path in (first_path, second_path):
            self.configure(path, [dict(clave="1", tipo_participante="Interno",
                                       id_usuario=member_id)])
            self.success(member.post(path + "/firmar",
                                     json={"confirmado":True,"trazos":STROKES}))
        today = now().date()
        params = {"usuario":member_id, "desde":(today-timedelta(days=1)).isoformat(),
                  "hasta":today.isoformat()}
        base = f"{ROUTES}/{org}/reportes"
        signers = self.success(self.admin.get(base + "/firmantes"))
        self.assertIn(member_id, [person["id_usuario"] for person in signers])
        result = self.success(self.admin.get(base + "/firmas", params=params))
        self.assertEqual(result["total"], 2)
        self.assertEqual({item["id_contrato"] for item in result["contratos"]}, {first, second})
        self.assertTrue(all(item["fecha_firma"].endswith("Z") for item in result["contratos"]))
        self.assertEqual(self.success(manager.get(base + "/firmas", params=params))["total"], 1)
        self.assertEqual(self.success(member.get(base + "/firmas", params=params))["total"], 2)
        self.assertEqual(member.get(base + "/firmas", params=params | {
            "usuario":manager_id}).status_code, 404)
        self.assertEqual(foreign.get(base + "/firmantes").status_code, 404)
        self.assertEqual(foreign.get(f"{ROUTES}/{other_org}/reportes/firmas",
                                     params=params).status_code, 404)
        self.assertEqual(self.admin.get(base + "/firmas", params=params | {
            "desde":"2026-02-30"}).status_code, 422)
        self.assertEqual(self.admin.get(base + "/firmas", params=params | {
            "desde":(today+timedelta(days=1)).isoformat()}).status_code, 422)
        later = (today+timedelta(days=1)).isoformat()
        self.assertEqual(self.success(self.admin.get(base + "/firmas", params={
            "usuario":member_id,"desde":later,"hasta":later}))["total"], 0)

if __name__ == "__main__":
    unittest.main()
