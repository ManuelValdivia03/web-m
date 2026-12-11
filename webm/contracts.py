"""Casos de uso de edición, autorización y firma de contratos."""
from datetime import date, timedelta
import hmac
import ipaddress
import json
import os
import re
import secrets

from .accounts import locked_org, membership, role_in, throttle
from .adapters import opaque_token, token_hash
from .db import date_string
from .domain import (ACTIVE, RuleError, active_signer, can_manage, clean, digest, email, event_record,
                     get_rectangle, now, require, valid_id, verify_chain)


class Contracts:
    CREATOR_NOTICE = {
        "Rechazado": "Un participante rechazó el contrato",
        "Completado": "El contrato se completó",
    }

    def __init__(self, db, vault, pdf, mailer, otp_key):
        self.db, self.vault, self.pdf, self.mailer, self.otp_key = db, vault, pdf, mailer, otp_key
        self.otp_minutes = int(os.getenv("WEBM_OTP_MIN", "10"))
        self.otp_attempts = int(os.getenv("WEBM_OTP_ATTEMPTS", "5"))

    @staticmethod
    def row(tx, contract_id, org):
        row = tx.one("SELECT * FROM contrato WHERE id_contrato=? AND id_organizacion=?", contract_id, org)
        require(row, "Contrato inexistente o sin acceso.", 404)
        return row

    @staticmethod
    def people(tx, contract):
        return tx.all("SELECT * FROM participante_firma WHERE id_contrato=? ORDER BY orden_firma",
                      contract["id_contrato"])

    @staticmethod
    def fields(tx, contract):
        return tx.all("SELECT * FROM campo_documento WHERE id_contrato=? ORDER BY pagina,id_campo",
                      contract["id_contrato"])

    @staticmethod
    def documents(tx, contract):
        return {d["finalidad"]: d for d in tx.all("SELECT * FROM documento_pdf WHERE id_contrato=?",
                                                  contract["id_contrato"])}

    def checked_file(self, document):
        return self.vault.get(document["referencia_archivo"], document["hash_sha256"])

    def record_document(self, tx, contract_id, purpose, saved):
        reference, checksum = saved
        tx.add("documento_pdf", id_contrato=contract_id, finalidad=purpose,
               referencia_archivo=reference, hash_sha256=checksum, fecha_incorporacion=now())

    @staticmethod
    def audit_head(tx, contract):
        return tx.one("""SELECT secuencia,hash_actual FROM evento_auditoria
            WHERE id_contrato=? ORDER BY secuencia DESC LIMIT 1""", contract["id_contrato"])

    def event(self, tx, contract, kind, actor, ip=None, **details):
        event = event_record(contract, self.audit_head(tx, contract), kind, actor, ip, **details)
        tx.add("evento_auditoria", **event)

    def authorize(self, tx, contract, user):
        role = role_in(tx, contract["id_organizacion"], user)
        participants = self.people(tx, contract)
        manager = can_manage(role, user, contract)
        participant = next((part for part in participants if part["id_usuario"] == user), None)
        require(manager or participant, "Contrato inexistente o sin acceso.", 404)
        return role, manager, participant, participants

    def list(self, org, user):
        with self.db.transaction(write=False) as tx:
            role = role_in(tx, org, user)
            rows = tx.all("""SELECT c.*,
                CASE WHEN c.estado IN ('PendienteFirma','EnProceso') AND ? = (
                    SELECT turno.id_usuario FROM participante_firma turno
                    WHERE turno.id_contrato=c.id_contrato AND turno.estado_participacion='Pendiente'
                    ORDER BY turno.orden_firma LIMIT 1
                ) THEN 1 ELSE 0 END AS es_mi_turno
                FROM contrato c WHERE c.id_organizacion=? AND
                (?='Administrador' OR (?='GestorContratos' AND c.id_responsable=?) OR EXISTS (
                    SELECT 1 FROM participante_firma p WHERE p.id_contrato=c.id_contrato AND p.id_usuario=?))
                ORDER BY c.id_contrato DESC""", user, org, role, role, user, user)
            return [self.summary(r) for r in rows]

    @staticmethod
    def summary(contract):
        result = dict(contract)
        for key in ("fecha_creacion", "fecha_inicio_firma"):
            result[key] = date_string(result[key])
        return result

    def create(self, org, user, title, blob, ip):
        title = clean(title, 180, "Título")
        pages = self.pdf.dimensions(blob)
        with self.db.transaction() as tx:
            locked_org(tx, org)
            role_in(tx, org, user, ("Administrador", "GestorContratos"))
            contract_id = tx.add("contrato", id_organizacion=org, id_creador=user, id_responsable=user,
                                 titulo=title, estado="Borrador", fecha_creacion=now())
            saved = self.vault.put(blob)
            self.record_document(tx, contract_id, "Original", saved)
            self.event(tx, self.row(tx, contract_id, org), "Creacion", ("Usuario", user), ip,
                       original_sha256=saved[1].hex(), paginas=len(pages))
            return contract_id

    def detail(self, org, contract_id, user, ip):
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            role, manager, participant, participants = self.authorize(tx, contract, user)
            if contract["estado"] != "Borrador":
                self.event(tx, contract, "Acceso", ("Usuario", user), ip)
            return self.detail_data(tx, contract, participants, participant, manager, role)

    def detail_data(self, tx, contract, participants, participant, manager=False, role=None, external=False):
        documents = self.documents(tx, contract)
        completed = contract["estado"] == "Completado"
        pages = []
        if not (external and completed):
            try:
                original = documents.get("Original")
                require(original, "El PDF original no está disponible.", 409)
                pages = self.pdf.dimensions(self.checked_file(original))
            except RuleError:
                if not completed:
                    raise
        active = active_signer(contract, participants)
        own = participant["id_participante"] if participant else None
        shown = [p for p in participants if not external or p["id_participante"] == own]
        fields = []
        for field in [] if not pages else self.fields(tx, contract):
            if external and field["tipo"] == "Firma" and field["id_participante"] != own:
                continue
            for key in ("x", "y", "ancho", "alto"):
                field[key] = float(field[key])
            fields.append(field)
        successor = tx.one("SELECT id_contrato FROM contrato WHERE id_contrato_anterior=?", contract["id_contrato"])
        return {
            "contrato": self.summary(contract) if not external else {
                key: self.summary(contract)[key] for key in ("id_contrato", "titulo", "estado")},
            "participantes": shown if manager else [
                {k: p[k] for k in ("id_participante", "nombre", "orden_firma", "estado_participacion")}
                for p in shown],
            "campos": fields, "paginas": pages, "propio": own,
            "turno": active["id_participante"] if active else None, "gestiona": manager,
            "administra": role == "Administrador", "sucesor": successor["id_contrato"] if successor and not external else None,
            "documentos": {name: item["hash_sha256"].hex() for name, item in documents.items()
                           if name != "Original" or pages},
        }

    def checked_fields(self, payload, keys, pages):
        result = []
        require(isinstance(payload, list) and len(payload) <= 250, "La lista de campos no es válida.")
        for field in payload:
            require(isinstance(field, dict), "Campo inválido.")
            kind = field.get("tipo")
            require(kind in ("Firma", "Texto", "Fecha"), "Tipo de campo inválido.")
            x, y, w, h = get_rectangle(field, pages)
            key = field.get("participante")
            if kind == "Firma":
                require(isinstance(key, str) and key in keys, "Asigna un firmante a cada campo de firma.")
                participant, value = keys[key], None
            else:
                participant, value = None, clean(field.get("valor_configurado"), 1000, "Valor del campo",
                                                multiline=kind == "Texto")
                if kind == "Fecha":
                    try:
                        require(date.fromisoformat(value).isoformat() == value, "Fecha inválida.")
                    except ValueError:
                        raise RuleError("Fecha inválida.") from None
            result.append(dict(tipo=kind, pagina=field["pagina"], x=x, y=y, ancho=w, alto=h,
                               valor_configurado=value, id_participante=participant))
        return result

    def update_draft(self, org, contract_id, user, data, ip):
        title = clean(data.get("titulo"), 180, "Título")
        people = data.get("participantes")
        require(isinstance(people, list) and len(people) <= 50, "La lista de firmantes no es válida.")
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, manager, _, _ = self.authorize(tx, contract, user)
            require(manager, "Sin permisos para editar.", 403)
            require(contract["estado"] == "Borrador", "La configuración está bloqueada.", 409)
            original = self.documents(tx, contract)["Original"]
            require(data.get("original_sha256") == original["hash_sha256"].hex(),
                    "El PDF cambió. Vuelve a abrir el borrador antes de guardar.", 409)
            require(type(data.get("revision")) is int and data["revision"] == contract["revision"],
                    "El borrador cambió. Vuelve a abrirlo antes de guardar.", 409)
            pages = self.pdf.dimensions(self.checked_file(original))
            tx.execute("DELETE FROM campo_documento WHERE id_contrato=?", (contract_id,))
            tx.execute("DELETE FROM participante_firma WHERE id_contrato=?", (contract_id,))
            keys, addresses = {}, set()
            for order, person in enumerate(people, 1):
                require(isinstance(person, dict), "Firmante inválido.")
                key = clean(person.get("clave"), 80, "Identificador")
                kind = person.get("tipo_participante")
                require(key not in keys and kind in ("Interno", "Externo"), "Firmante inválido o repetido.")
                member = person.get("id_usuario")
                if kind == "Interno":
                    require(valid_id(member) and membership(tx, org, member), "El firmante interno debe pertenecer a la organización.")
                    account = tx.one("SELECT nombre,correo_electronico FROM usuario WHERE id_usuario=?", member)
                    name, address = account["nombre"], account["correo_electronico"]
                else:
                    member = None
                    name, address = clean(person.get("nombre"), 150, "Firmante"), email(person.get("correo_electronico"))
                require(address not in addresses, "Cada correo puede aparecer una sola vez en el flujo.")
                addresses.add(address)
                keys[key] = tx.add("participante_firma", id_contrato=contract_id, tipo_participante=kind,
                                   id_usuario=member, nombre=name, correo_electronico=address,
                                   orden_firma=order, estado_participacion="Pendiente")
            fields = self.checked_fields(data.get("campos"), keys, pages)
            for field in fields:
                tx.add("campo_documento", id_contrato=contract_id, id_documento_original=original["id_documento"], **field)
            tx.execute("UPDATE contrato SET titulo=?,revision=revision+1 WHERE id_contrato=?", (title, contract_id))
            self.event(tx, contract, "EdicionBorrador", ("Usuario", user), ip, participantes=len(people), campos=len(fields))
            return contract["revision"] + 1

    def replace_original(self, org, contract_id, user, blob, ip):
        pages = self.pdf.dimensions(blob)
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, manager, _, _ = self.authorize(tx, contract, user)
            require(manager, "Sin permisos para editar.", 403)
            require(contract["estado"] == "Borrador", "La configuración está bloqueada.", 409)
            for field in self.fields(tx, contract):
                get_rectangle({k: float(v) if k in ("x", "y", "ancho", "alto") else v for k, v in field.items()}, pages)
            original = self.documents(tx, contract)["Original"]
            reference, checksum = self.vault.put(blob)
            tx.execute("""UPDATE documento_pdf SET referencia_archivo=?,hash_sha256=?,fecha_incorporacion=?
                        WHERE id_documento=?""", (reference, checksum, now(), original["id_documento"]))
            tx.execute("UPDATE contrato SET revision=revision+1 WHERE id_contrato=?", (contract_id,))
            self.event(tx, contract, "SustitucionOriginal", ("Usuario", user), ip,
                       anterior_sha256=original["hash_sha256"].hex(), original_sha256=checksum.hex())

    def start(self, org, contract_id, user, ip):
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, manager, _, participants = self.authorize(tx, contract, user)
            require(manager, "Sin permisos para iniciar el flujo.", 403)
            require(contract["estado"] == "Borrador", "El contrato ya salió de Borrador.", 409)
            require(participants, "Agrega al menos un firmante.")
            require([p["orden_firma"] for p in participants] == list(range(1,len(participants)+1)),
                    "Revisa el orden de firma.")
            original = self.documents(tx, contract)["Original"]
            pages = self.pdf.dimensions(self.checked_file(original))
            fields = self.fields(tx, contract)
            for field in fields:
                get_rectangle({k: float(v) if k in ("x", "y", "ancho", "alto") else v for k, v in field.items()}, pages)
            assigned = {f["id_participante"] for f in fields if f["tipo"] == "Firma"}
            for p in participants:
                require(p["id_participante"] in assigned, f"Agrega un campo de firma para {p['nombre']}.")
                require(not p["id_usuario"] or membership(tx, org, p["id_usuario"]),
                        f"{p['nombre']} ya no pertenece a la organización.")
            tx.execute("UPDATE contrato SET estado='PendienteFirma',fecha_inicio_firma=? WHERE id_contrato=?",
                       (now(), contract_id))
            self.event(tx, contract, "Inicio", ("Usuario", user), ip, participantes=len(participants),
                       original_sha256=original["hash_sha256"].hex())
            return self.turn_notice(tx, contract, participants[0])

    def cancel(self, org, contract_id, user, data, ip):
        require(data.get("confirmado") is True, "Confirma la cancelación.")
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, manager, _, _ = self.authorize(tx, contract, user)
            require(manager, "Sin permisos para cancelar.", 403)
            require(contract["estado"] in ACTIVE, "El contrato no está en un flujo activo.", 409)
            tx.execute("UPDATE contrato SET estado='Cancelado' WHERE id_contrato=?", (contract_id,))
            self.close_invitations(tx, contract_id)
            self.event(tx, contract, "Cancelacion", ("Usuario", user), ip)

    def reassign(self, org, contract_id, user, data, ip):
        new_owner = data.get("id_usuario")
        require(valid_id(new_owner), "Selecciona un responsable.")
        with self.db.transaction() as tx:
            locked_org(tx, org)
            role_in(tx, org, user, ("Administrador",))
            contract = self.row(tx, contract_id, org)
            candidate = membership(tx, org, new_owner)
            require(candidate and candidate["rol"] in ("Administrador", "GestorContratos"),
                    "Selecciona un administrador o gestor activo.")
            if new_owner != contract["id_responsable"]:
                tx.execute("UPDATE contrato SET id_responsable=? WHERE id_contrato=?", (new_owner, contract_id))
                self.event(tx, contract, "Reasignacion", ("Usuario", user), ip,
                           anterior=str(contract["id_responsable"]), responsable=str(new_owner))

    def successor(self, org, contract_id, user, ip):
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, manager, _, participants = self.authorize(tx, contract, user)
            require(manager, "Sin permisos para crear otra versión.", 403)
            require(contract["estado"] == "Rechazado" and
                    not tx.one("SELECT id_contrato FROM contrato WHERE id_contrato_anterior=?", contract_id),
                    "Solo puedes crear un sucesor de un contrato rechazado.", 409)
            new_id = tx.add("contrato", id_organizacion=org, id_creador=user, id_responsable=user,
                            titulo=contract["titulo"], estado="Borrador", fecha_creacion=now(),
                            id_contrato_anterior=contract_id)
            original = self.documents(tx, contract)["Original"]
            saved = self.vault.put(self.checked_file(original))
            self.record_document(tx, new_id, "Original", saved)
            new_doc = tx.one("SELECT id_documento FROM documento_pdf WHERE id_contrato=?", new_id)["id_documento"]
            keys = {}
            for participant in participants:
                old = participant.pop("id_participante")
                participant.update(id_contrato=new_id, estado_participacion="Pendiente")
                keys[old] = tx.add("participante_firma", **participant)
            for field in self.fields(tx, contract):
                field.pop("id_campo")
                field.update(id_contrato=new_id, id_documento_original=new_doc,
                             id_participante=keys.get(field["id_participante"]))
                tx.add("campo_documento", **field)
            self.event(tx, contract, "SucesorCreado", ("Usuario", user), ip, sucesor=str(new_id))
            self.event(tx, self.row(tx, new_id, org), "Creacion", ("Usuario", user), ip,
                       anterior=str(contract_id), original_sha256=saved[1].hex())
            return new_id

    def turn_notice(self, tx, contract, person):
        if person["tipo_participante"] == "Externo":
            return self.new_external_invitation(tx, contract, person)
        return person["correo_electronico"], "Tienes un contrato por firmar en Quorum", (
            f"Tu turno está habilitado para «{contract['titulo']}».\n" +
            self.mailer.link(f"/contratos/{contract['id_organizacion']}/{contract['id_contrato']}"))

    def new_external_invitation(self, tx, contract, person, delivery=False, actor=("Sistema", None), ip=None):
        token, instant = opaque_token(), now()
        part = person["id_participante"]
        tx.execute("""UPDATE invitacion_firma SET estado_invitacion=
            CASE WHEN fecha_expiracion<=? THEN 'Expirada' ELSE 'Revocada' END
            WHERE id_participante_reservado=?""", (instant, part))
        invitation = tx.add("invitacion_firma", id_participante=part,
                            referencia_token_seguro=token_hash(token), fecha_emision=instant,
                            fecha_expiracion=instant+timedelta(days=7), estado_invitacion="Activa")
        self.event(tx, contract, "InvitacionEntrega" if delivery else "InvitacionFirma", actor, ip,
                   participante=str(part), invitacion=str(invitation))
        subject = "Documentos del contrato disponibles" if delivery else "Invitación para firmar un contrato"
        return person["correo_electronico"], subject, (
            f"{subject}: «{contract['titulo']}».\nAbre el enlace y verifica tu correo para continuar.\n"
            + self.mailer.link("/externo", token))

    def resend(self, org, contract_id, user, data, ip):
        destination, participant_id = data.get("destino"), data.get("id_participante")
        require(destination in (None, "creador") and
                ("id_participante" not in data or (destination is None and valid_id(participant_id))),
                "Selecciona un destino válido para el reenvío.")
        throttle(self.db, f"reenvio:{user}:{contract_id}", 300, 6)
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, manager, _, participants = self.authorize(tx, contract, user)
            require(manager, "Sin permisos para reenviar.", 403)
            if destination == "creador":
                state = contract["estado"]
                require(state in self.CREATOR_NOTICE, "El aviso está disponible para contratos rechazados o completados.", 409)
                self.event(tx, contract, "ReenvioAvisoCreador", ("Usuario", user), ip, estado=state)
                return self.creator_notice(tx, contract, state)
            if contract["estado"] == "Completado":
                person = next((p for p in participants if p["id_participante"] == participant_id
                               and p["tipo_participante"] == "Externo"), None)
                require(person, "Selecciona un participante externo.", 404)
                return self.new_external_invitation(tx, contract, person, True, ("Usuario", user), ip)
            require(participant_id is None, "El reenvío del turno usa el firmante activo.")
            person = active_signer(contract, participants)
            require(person, "El contrato no tiene un turno activo.", 409)
            if person["tipo_participante"] == "Externo":
                return self.new_external_invitation(tx, contract, person, False, ("Usuario", user), ip)
            self.event(tx, contract, "ReenvioTurno", ("Usuario", user), ip, participante=str(person["id_participante"]))
            return self.turn_notice(tx, contract, person)

    @staticmethod
    def close_invitations(tx, contract_id):
        tx.execute("""UPDATE invitacion_firma SET estado_invitacion='Cerrada' WHERE estado_invitacion='Activa'
                    AND id_participante IN (SELECT id_participante FROM participante_firma WHERE id_contrato=?)""",
                   (contract_id,))

    def access_external(self, tx, hash_column, verifier):
        if hash_column == "invite":
            select = "i.referencia_token_seguro=?"
        else:
            select = """EXISTS (SELECT 1 FROM sesion_externa se WHERE se.id_invitacion=i.id_invitacion
                AND se.hash_token_sesion=? AND se.fecha_expiracion>?)"""
        values = (verifier,) if hash_column == "invite" else (verifier, now())
        sql = f"""SELECT i.*,p.id_contrato,c.id_organizacion FROM invitacion_firma i
            JOIN participante_firma p ON p.id_participante=i.id_participante
            JOIN contrato c ON c.id_contrato=p.id_contrato WHERE {select}"""
        draft = tx.one(sql, *values)
        require(draft, "Enlace o sesión inválida o vencida.", 401)
        locked_org(tx, draft["id_organizacion"])
        invitation = tx.one(sql, *values)
        require(invitation and invitation["estado_invitacion"] == "Activa"
                and str(invitation["fecha_expiracion"]) > str(now()), "Enlace o sesión inválida o vencida.", 401)
        contract = self.row(tx, invitation["id_contrato"], invitation["id_organizacion"])
        participants = self.people(tx, contract)
        person = next((p for p in participants if p["id_participante"] == invitation["id_participante"]), None)
        active = active_signer(contract, participants)
        require(person and person["tipo_participante"] == "Externo" and (
                (contract["estado"] == "Completado" and person["estado_participacion"] == "Firmada")
                or (active and active["id_participante"] == person["id_participante"])),
                "El enlace ya no corresponde a un turno disponible.", 403)
        return invitation, contract, person, participants

    def otp(self, data, ip):
        verifier = token_hash(data.get("token"))
        throttle(self.db, f"otp:ip:{ip}", 600, 18)
        throttle(self.db, f"otp:token:{verifier.hex()}", 600, 3)
        with self.db.transaction() as tx:
            invitation, contract, person, _ = self.access_external(tx, "invite", verifier)
            invite = invitation["id_invitacion"]
            instant, code = now(), f"{secrets.randbelow(1000000):06d}"
            tx.execute("""UPDATE desafio_otp SET estado_desafio=CASE WHEN fecha_expiracion<=? THEN
                'Expirado' ELSE 'Invalidado' END WHERE id_invitacion_reservada=?""", (instant,invite))
            tx.add("desafio_otp", id_invitacion=invite, verificador_protegido=self.otp_verifier(invite, code),
                   fecha_emision=instant, fecha_expiracion=instant+timedelta(minutes=self.otp_minutes), estado_desafio="Vigente")
            self.event(tx, contract, "CodigoSolicitado", ("Externo", person["id_participante"]), ip)
            return person["correo_electronico"], "Código de acceso a Quorum", (
                f"Tu código es {code}. Caduca en {self.otp_minutes} minutos.")

    def otp_verifier(self, invite, code):
        return hmac.digest(self.otp_key, f"WEBM-OTP:{invite}:{code}".encode(), "sha256")

    def verify_otp(self, data, ip):
        verifier = token_hash(data.get("token"))
        code = data.get("codigo")
        require(isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code), "Captura los seis dígitos del código.")
        throttle(self.db, f"verificar:ip:{ip}", 600, 40)
        throttle(self.db, f"verificar:token:{verifier.hex()}", 600, 16)
        token = None
        with self.db.transaction() as tx:
            invitation, contract, person, _ = self.access_external(tx, "invite", verifier)
            invite = invitation["id_invitacion"]
            challenge = tx.one("SELECT * FROM desafio_otp WHERE id_invitacion_reservada=?", invite)
            instant = now()
            require(challenge and str(challenge["fecha_expiracion"]) > str(instant),
                    "Código vencido o agotado. Solicita uno nuevo.", 409)
            valid = hmac.compare_digest(challenge["verificador_protegido"], self.otp_verifier(invite, code))
            actor = ("Externo", person["id_participante"])
            if valid:
                tx.execute("UPDATE desafio_otp SET estado_desafio='Usado',fecha_uso=? WHERE id_desafio=?",
                           (instant, challenge["id_desafio"]))
                token = opaque_token()
                tx.add("sesion_externa", id_invitacion=invite, hash_token_sesion=token_hash(token),
                       fecha_expiracion=instant+timedelta(minutes=30))
                self.event(tx, contract, "CorreoVerificado", actor, ip)
            else:
                count = challenge["intentos_fallidos"] + 1
                tx.execute("UPDATE desafio_otp SET intentos_fallidos=?,estado_desafio=? WHERE id_desafio=?",
                           (count, "Invalidado" if count >= self.otp_attempts else "Vigente",
                            challenge["id_desafio"]))
                self.event(tx, contract, "CodigoIncorrecto", actor, ip)
        require(token, "El código es incorrecto.", 401)
        return token

    def guest_detail(self, guest_token, ip):
        with self.db.transaction() as tx:
            _, contract, person, participants = self.access_external(tx, "session", token_hash(guest_token))
            self.event(tx, contract, "Acceso", ("Externo", person["id_participante"]), ip)
            return self.detail_data(tx, contract, participants, person, external=True)

    def signer_context(self, tx, org, contract_id, user, guest_token):
        if guest_token is not None:
            _, contract, person, participants = self.access_external(tx, "session", token_hash(guest_token))
            actor = ("Externo", person["id_participante"])
        else:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, _, person, participants = self.authorize(tx, contract, user)
            actor = ("Usuario", user)
        active = active_signer(contract, participants)
        require(person and active and active["id_participante"] == person["id_participante"],
                "Solo puede actuar el firmante con turno activo.", 403)
        return contract, person, participants, actor

    def sign(self, org, contract_id, user, guest_token, data, ip):
        require(data.get("confirmado") is True, "Confirma expresamente tu firma.")
        blob = self.pdf.render_strokes(data.get("trazos"))
        with self.db.transaction() as tx:
            contract, person, participants, actor = self.signer_context(tx, org, contract_id, user, guest_token)
            part, cid = person["id_participante"], contract["id_contrato"]
            original = self.documents(tx, contract)["Original"]
            self.checked_file(original)
            reference, checksum = self.vault.put(blob)
            tx.add("firma_confirmada", id_participante=part, referencia_firma_visual=reference,
                   hash_firma_visual=checksum, fecha_confirmacion=now())
            tx.execute("UPDATE participante_firma SET estado_participacion='Firmada' WHERE id_participante=?", (part,))
            tx.execute("UPDATE invitacion_firma SET estado_invitacion='Cerrada' WHERE id_participante_reservado=?", (part,))
            tx.execute("UPDATE contrato SET estado='EnProceso' WHERE id_contrato=?", (cid,))
            self.event(tx, contract, "FirmaConfirmada", actor, ip, participante=str(part),
                       firma_sha256=checksum.hex(), original_sha256=original["hash_sha256"].hex(),
                       correo_verificado=guest_token is not None)
            pending = next((p for p in participants if p["orden_firma"] > person["orden_firma"]
                            and p["estado_participacion"] == "Pendiente"), None)
            if pending and (not pending["id_usuario"] or membership(tx, contract["id_organizacion"], pending["id_usuario"])):
                return contract, self.turn_notice(tx, contract, pending), False
            return contract, None, pending is None

    def reject(self, org, contract_id, user, guest_token, data, ip):
        reason = clean(data.get("motivo", ""), 1000, "Motivo", required=False, multiline=True)
        require(data.get("confirmado") is True, "Confirma el rechazo.")
        with self.db.transaction() as tx:
            contract, person, _, actor = self.signer_context(tx, org, contract_id, user, guest_token)
            cid = contract["id_contrato"]
            tx.execute("UPDATE participante_firma SET estado_participacion='Rechazada' WHERE id_participante=?",
                       (person["id_participante"],))
            tx.execute("UPDATE contrato SET estado='Rechazado' WHERE id_contrato=?", (cid,))
            self.close_invitations(tx, cid)
            self.event(tx, contract, "Rechazo", actor, ip, participante=str(person["id_participante"]), motivo=reason)
            return self.creator_notice(tx, contract, "Rechazado")

    def creator_notice(self, tx, contract, state):
        label = self.CREATOR_NOTICE[state]
        address = tx.one("SELECT correo_electronico FROM usuario WHERE id_usuario=?", contract["id_creador"])
        return address["correo_electronico"], label, (
            f"{label}: «{contract['titulo']}».\n" +
            self.mailer.link(f"/contratos/{contract['id_organizacion']}/{contract['id_contrato']}"))

    def finalization_snapshot(self, org, contract_id, user=None):
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            if user is not None:
                _, manager, _, _ = self.authorize(tx, contract, user)
                require(manager, "Sin permisos para recuperar el cierre.", 403)
            if contract["estado"] == "Completado":
                return None
            require(contract["estado"] == "EnProceso", "El contrato no está listo para cerrar.", 409)
            participants = tx.all("""SELECT p.*,f.fecha_confirmacion,f.hash_firma_visual,f.referencia_firma_visual
                            FROM participante_firma p LEFT JOIN firma_confirmada f ON f.id_participante=p.id_participante
                            WHERE p.id_contrato=? ORDER BY p.orden_firma""", contract_id)
            require(participants and all(p["estado_participacion"] == "Firmada" and p["referencia_firma_visual"]
                                        for p in participants), "Quedan firmas por confirmar.", 409)
            events = tx.all("SELECT * FROM evento_auditoria WHERE id_contrato=? ORDER BY secuencia", contract_id)
            require(verify_chain(events, contract=contract)[0], "Falló la verificación de la cadena de auditoría.", 409)
            return contract, participants, self.documents(tx, contract)["Original"], self.fields(tx, contract), events

    def complete(self, org, contract_id, user=None):
        snapshot = self.finalization_snapshot(org, contract_id, user)
        if snapshot is None:
            return []
        contract, participants, original, fields, events = snapshot
        blobs = {p["id_participante"]: self.vault.get(p["referencia_firma_visual"], p["hash_firma_visual"])
                 for p in participants}
        visible = self.pdf.compose(self.checked_file(original), fields, blobs)
        final = self.pdf.sign(visible)
        final_saved = self.vault.put(final)
        for _ in range(3):
            closing = event_record(contract, events[-1], "Finalizacion", ("Sistema", None),
                                   final_sha256=final_saved[1].hex(), original_sha256=original["hash_sha256"].hex(),
                                   corte=events[-1]["secuencia"]+1)
            trail = self.pdf.audit_pdf(contract, original["hash_sha256"], final_saved[1], [*events, closing], participants)
            trail_saved = self.vault.put(trail)
            with self.db.transaction() as tx:
                locked_org(tx, org)
                current = self.row(tx, contract_id, org)
                if current["estado"] == "Completado":
                    return []
                require(current["estado"] == "EnProceso", "El contrato cambió de estado durante el cierre.", 409)
                if user is not None:
                    _, manager, _, _ = self.authorize(tx, current, user)
                    require(manager, "Sin permisos para recuperar el cierre.", 403)
                last = self.audit_head(tx, current)
                if last["hash_actual"] != closing["hash_anterior"] or last["secuencia"] != closing["secuencia"]-1:
                    events = tx.all("SELECT * FROM evento_auditoria WHERE id_contrato=? ORDER BY secuencia", contract_id)
                    require(verify_chain(events, contract=current)[0], "Falló la verificación de la auditoría.", 409)
                    continue
                self.vault.get(*final_saved)
                self.vault.get(*trail_saved)
                self.record_document(tx, contract_id, "Final", final_saved)
                self.record_document(tx, contract_id, "AuditTrail", trail_saved)
                tx.add("evento_auditoria", **closing)
                tx.execute("UPDATE contrato SET estado='Completado' WHERE id_contrato=?", (contract_id,))
                messages = [self.creator_notice(tx, contract, "Completado")]
                for person in participants:
                    if person["tipo_participante"] == "Externo":
                        messages.append(self.new_external_invitation(tx, contract, person, True))
                return messages
        raise RuleError("Hubo actividad durante el cierre. Vuelve a intentar la generación.", 409)

    def get_file(self, purpose, page, ip, org=None, contract_id=None, user=None, guest_token=None):
        require(purpose in ("Original", "Final", "AuditTrail"), "Documento inexistente.", 404)
        with self.db.transaction() as tx:
            if guest_token is not None:
                _, contract, participant, _ = self.access_external(tx, "session", token_hash(guest_token))
                actor = ("Externo", participant["id_participante"])
                manager = False
            else:
                locked_org(tx, org)
                contract = self.row(tx, contract_id, org)
                _, manager, _, _ = self.authorize(tx, contract, user)
                actor = ("Usuario", user)
            if purpose == "Original":
                require((page is not None and (guest_token is None or contract["estado"] in ACTIVE)) or (manager and page is None),
                        "Vista de documento no disponible.", 403)
            else:
                require(page is None and contract["estado"] == "Completado", "Documento todavía no disponible.", 404)
            item = self.documents(tx, contract).get(purpose)
            require(item, "Documento inexistente.", 404)
            blob = self.checked_file(item)
            if page is None:
                self.event(tx, contract, "Descarga", actor, ip, finalidad=purpose,
                           documento_sha256=item["hash_sha256"].hex())
        if page is not None:
            return self.pdf.preview(blob, page)
        return blob

    def audit(self, org, contract_id, user, anchor_seq=None, anchor_hash=None):
        with self.db.transaction() as tx:
            locked_org(tx, org)
            contract = self.row(tx, contract_id, org)
            _, manager, _, _ = self.authorize(tx, contract, user)
            events = tx.all("SELECT * FROM evento_auditoria WHERE id_contrato=? ORDER BY secuencia", contract_id)
            if not manager:
                visible = [e for e in events if (e["id_usuario_actor"] == user or e["tipo_evento"] in (
                    "Inicio", "Rechazo", "Cancelacion", "Finalizacion"))]
                return {"eventos": [self.public_event(e) for e in visible], "completa": False}
            anchor = None
            if anchor_seq is not None or anchor_hash is not None:
                require(anchor_seq and anchor_seq > 0 and anchor_hash and re.fullmatch("[a-fA-F0-9]{64}", anchor_hash),
                        "Captura una secuencia positiva y un hash SHA-256 de 64 caracteres.")
                anchor = (anchor_seq, anchor_hash.lower())
            try:
                valid, bad = verify_chain(events, anchor, contract)
            except (ValueError, TypeError, OverflowError):
                valid, bad = False, None
            files = {}
            for purpose, item in self.documents(tx, contract).items():
                try:
                    self.checked_file(item)
                    files[purpose] = True
                except RuleError:
                    files[purpose] = False
            closing = next((e for e in events if e["tipo_evento"] == "Finalizacion"), None)
            return {"eventos": [self.full_event(e) for e in events], "completa": True, "cadena_integra": valid,
                    "primera_discrepancia": bad, "con_ancla": bool(anchor), "archivos": files,
                    "corte": self.public_event(closing) | {"hash": closing["hash_actual"].hex()} if closing else None}

    @staticmethod
    def public_event(event):
        return {"secuencia": event["secuencia"], "tipo_evento": event["tipo_evento"],
                "fecha_hora": date_string(event["fecha_hora"])}

    @classmethod
    def full_event(cls, event):
        return cls.public_event(event) | {
            "tipo_actor": event["tipo_actor"], "id_usuario_actor": event["id_usuario_actor"],
            "id_participante_actor": event["id_participante_actor"],
            "direccion_ip": str(ipaddress.ip_address(event["direccion_ip"])) if event["direccion_ip"] else None,
            "datos_evento": json.loads(event["datos_evento"]),
            "hash_anterior": event["hash_anterior"].hex(), "hash_actual": event["hash_actual"].hex(),
        }
