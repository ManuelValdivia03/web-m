"""Casos de uso de cuentas, sesiones y organizaciones."""
from datetime import timedelta
from time import time
import hmac
import os
import re
import secrets

from .adapters import new_password, opaque_token, password_matches, token_hash
from .domain import ROLES, canonical_json, clean, digest, email, now, require
from .passwords import checked_password


def throttle(db, key, seconds, maximum):
    key = digest(key.encode())
    current = int(time())
    with db.transaction() as tx:
        prefix = "INSERT OR IGNORE" if tx.sqlite else "INSERT IGNORE"
        tx.execute(f"{prefix} INTO limite_solicitud (clave,inicio,intentos) VALUES (?,?,0)", (key, current))
        row = tx.one("SELECT inicio,intentos FROM limite_solicitud WHERE clave=? FOR UPDATE", key)
        started, count = row["inicio"], row["intentos"]
        if current - started >= seconds:
            started, count = current, 0
        require(count < maximum, "Demasiados intentos. Vuelve a intentarlo más tarde.", 429)
        tx.execute("UPDATE limite_solicitud SET inicio=?,intentos=? WHERE clave=?", (started, count+1, key))


def membership(tx, org, user):
    return tx.one("""SELECT * FROM membresia_organizacion WHERE id_organizacion_activa=?
                  AND id_usuario=?""", org, user)


def locked_org(tx, org):
    record = tx.one("SELECT * FROM organizacion WHERE id_organizacion=? FOR UPDATE", org)
    require(record, "Organización inexistente o sin acceso.", 404)
    return record


def role_in(tx, org, user, roles=ROLES):
    member = membership(tx, org, user)
    require(member and member["rol"] in roles, "Organización inexistente o sin acceso.", 404)
    return member["rol"]


class Accounts:
    def __init__(self, db, mailer, otp_key):
        self.db, self.mailer = db, mailer
        self.otp_key = otp_key
        self.otp_minutes = int(os.getenv("WEBM_OTP_MIN", "10"))
        self.otp_attempts = int(os.getenv("WEBM_OTP_ATTEMPTS", "5"))
        self.idle = timedelta(minutes=int(os.getenv("WEBM_SESSION_IDLE_MIN", "30")))

    def otp_verifier(self, challenge, code):
        return hmac.digest(self.otp_key, b"WEBM-CUENTA-OTP:" + challenge + code.encode("ascii"), "sha256")

    @staticmethod
    def read_code(data):
        challenge = token_hash(data.get("desafio"))
        code = data.get("codigo")
        require(isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code), "Captura los seis dígitos del código.")
        return challenge, code

    def issue_code(self, tx, purpose, address, credential, name=None, binding=None):
        token, code = opaque_token(), f"{secrets.randbelow(1_000_000):06d}"
        challenge = token_hash(token)
        instant = now()
        tx.execute("DELETE FROM desafio_cuenta WHERE fecha_expiracion<=?", (instant,))
        tx.add("desafio_cuenta", hash_desafio=challenge, proposito=purpose, correo=address,
               nombre=name, credencial_nueva=credential, vinculacion=binding,
               verificador=self.otp_verifier(challenge, code),
               fecha_expiracion=instant + timedelta(minutes=self.otp_minutes))
        subject = "Código para verificar tu cuenta" if purpose == "Registro" else "Código para cambiar tu contraseña"
        return token, (address, subject, f"Tu código es {code}. Caduca en {self.otp_minutes} minutos.")

    def register(self, data, ip):
        throttle(self.db, f"registro:{ip}", 900, 8)
        name, address = clean(data.get("nombre"), 150, "Nombre"), email(data.get("correo"))
        password = checked_password(data.get("contrasena"), name, address)
        throttle(self.db, f"registro-correo:{address}", 600, 3)
        credential = new_password(password)
        with self.db.transaction() as tx:
            require(not tx.one("SELECT id_usuario FROM usuario WHERE correo_electronico=?", address),
                    "Ya existe una cuenta con ese correo.", 409)
            return self.issue_code(tx, "Registro", address, credential, name=name)

    @staticmethod
    def password_binding(user, session, row):
        return digest(canonical_json([user, session, row["correo_electronico"],
                                      row["credencial_autenticacion"]]).encode("utf-8"))

    def verify_code(self, data, ip, user=None, session=None):
        challenge, code = self.read_code(data)
        throttle(self.db, f"verificar-cuenta:{ip}", 600, 40)
        purpose = "Registro" if user is None else "Contrasena"
        session_token = None
        with self.db.transaction() as tx:
            pending = tx.one("""SELECT * FROM desafio_cuenta WHERE hash_desafio=? AND proposito=?
                               AND fecha_expiracion>? FOR UPDATE""", challenge, purpose, now())
            require(pending and pending["intentos_fallidos"] < self.otp_attempts,
                    "Código vencido o agotado. Solicita uno nuevo.", 409)
            if user is not None:
                row = tx.one("""SELECT correo_electronico,credencial_autenticacion FROM usuario
                    WHERE id_usuario=? FOR UPDATE""", user)
                require(row and pending["vinculacion"] == self.password_binding(user, session, row) and
                        tx.one("""SELECT id_sesion FROM sesion_usuario WHERE hash_token_sesion=?
                            AND id_usuario=? AND fecha_revocacion IS NULL AND fecha_expiracion>?
                            AND fecha_ultima_actividad>=?""", token_hash(session), user, now(), now()-self.idle),
                        "La cuenta o sesión cambió. Solicita otro código.", 409)
            if hmac.compare_digest(pending["verificador"], self.otp_verifier(challenge, code)):
                if user is None:
                    user = tx.add("usuario", nombre=pending["nombre"], correo_electronico=pending["correo"],
                                  credencial_autenticacion=pending["credencial_nueva"])
                else:
                    self.replace_password(tx, user, pending["credencial_nueva"])
                tx.execute("DELETE FROM desafio_cuenta WHERE hash_desafio=?", (challenge,))
                session_token = self.open_session(tx, user)
            else:
                tx.execute("UPDATE desafio_cuenta SET intentos_fallidos=intentos_fallidos+1 WHERE hash_desafio=?",
                           (challenge,))
        require(session_token, "El código es incorrecto.", 401)
        return session_token

    @staticmethod
    def replace_password(tx, user, credential):
        tx.execute("UPDATE usuario SET credencial_autenticacion=? WHERE id_usuario=?", (credential, user))
        tx.execute("UPDATE sesion_usuario SET fecha_revocacion=? WHERE id_usuario=? AND fecha_revocacion IS NULL",
                   (now(), user))

    def request_recovery(self, data, ip):
        throttle(self.db, f"recuperar:ip:{ip}", 600, 15)
        address = email(data.get("correo"))
        throttle(self.db, f"recuperar:correo:{address}", 600, 3)
        token, code = opaque_token(), f"{secrets.randbelow(1_000_000):06d}"
        challenge, instant = token_hash(token), now()
        with self.db.transaction() as tx:
            row = tx.one("SELECT * FROM usuario WHERE correo_electronico=?", address)
            binding = self.password_binding(row["id_usuario"], None, row) if row else secrets.token_bytes(32)
            tx.execute("DELETE FROM desafio_recuperacion WHERE fecha_expiracion<=?", (instant,))
            tx.add("desafio_recuperacion", hash_desafio=challenge, correo=address, vinculacion=binding,
                   verificador=self.otp_verifier(challenge, code),
                   fecha_expiracion=instant + timedelta(minutes=self.otp_minutes))
        message = (address, "Código para recuperar tu cuenta de Quorum",
                   f"Tu código es {code}. Caduca en {self.otp_minutes} minutos.")
        return token, message if row else None

    def recover_password(self, data, ip):
        challenge, code = self.read_code(data)
        throttle(self.db, f"verificar-recuperacion:{ip}", 600, 40)
        with self.db.transaction() as tx:
            pending = tx.one("""SELECT * FROM desafio_recuperacion WHERE hash_desafio=?
                               AND fecha_expiracion>? FOR UPDATE""", challenge, now())
            require(pending and pending["intentos_fallidos"] < self.otp_attempts,
                    "Código vencido o agotado. Solicita uno nuevo.", 409)
            if hmac.compare_digest(pending["verificador"], self.otp_verifier(challenge, code)):
                row = tx.one("SELECT * FROM usuario WHERE correo_electronico=? FOR UPDATE", pending["correo"])
                require(row and pending["vinculacion"] == self.password_binding(row["id_usuario"], None, row),
                        "Código vencido o agotado. Solicita uno nuevo.", 409)
                password = checked_password(data.get("nueva"), row["nombre"], row["correo_electronico"])
                require(not password_matches(password, row["credencial_autenticacion"]),
                        "La contraseña nueva debe ser distinta.")
                self.replace_password(tx, row["id_usuario"], new_password(password))
                tx.execute("DELETE FROM desafio_recuperacion WHERE hash_desafio=?", (challenge,))
                return
            tx.execute("UPDATE desafio_recuperacion SET intentos_fallidos=intentos_fallidos+1 WHERE hash_desafio=?",
                       (challenge,))
        require(False, "El código es incorrecto.", 401)

    def login(self, data, ip):
        address = email(data.get("correo"))
        throttle(self.db, f"login:ip:{ip}", 900, 35)
        throttle(self.db, f"login:correo:{address}", 900, 8)
        with self.db.transaction(write=False) as tx:
            row = tx.one("SELECT * FROM usuario WHERE correo_electronico=?", address)
        valid = password_matches(data.get("contrasena"), row["credencial_autenticacion"] if row else None)
        require(valid, "Correo o contraseña incorrectos.", 401)
        with self.db.transaction() as tx:
            current = tx.one("SELECT credencial_autenticacion,correo_electronico FROM usuario WHERE id_usuario=? FOR UPDATE",
                             row["id_usuario"])
            require(current and current["credencial_autenticacion"] == row["credencial_autenticacion"] and
                    current["correo_electronico"] == address, "Correo o contraseña incorrectos.", 401)
            return self.open_session(tx, row["id_usuario"])

    @staticmethod
    def open_session(tx, user):
        instant, token = now(), opaque_token()
        tx.add("sesion_usuario", id_usuario=user, hash_token_sesion=token_hash(token),
               fecha_creacion=instant, fecha_ultima_actividad=instant, fecha_expiracion=instant+timedelta(hours=12))
        return token

    def session(self, token):
        verifier = token_hash(token)
        instant = now()
        with self.db.transaction() as tx:
            session = tx.one("""SELECT id_usuario,id_sesion,fecha_ultima_actividad
                FROM sesion_usuario WHERE hash_token_sesion=? AND fecha_revocacion IS NULL AND
                fecha_expiracion>? AND fecha_ultima_actividad>=?""", verifier, instant, instant-self.idle)
            require(session, "Inicia sesión para continuar.", 401)
            if str(session["fecha_ultima_actividad"]) < str(instant-timedelta(seconds=60)):
                tx.execute("""UPDATE sesion_usuario SET fecha_ultima_actividad=?
                           WHERE id_sesion=? AND fecha_revocacion IS NULL AND fecha_ultima_actividad<?""",
                           (instant, session["id_sesion"], instant))
            return session["id_usuario"]

    def logout(self, token):
        with self.db.transaction() as tx:
            tx.execute("UPDATE sesion_usuario SET fecha_revocacion=? WHERE hash_token_sesion=? AND fecha_revocacion IS NULL",
                       (now(), token_hash(token)))

    def profile(self, user, data=None):
        with self.db.transaction(write=False) as tx:
            row = tx.one("SELECT id_usuario,nombre,correo_electronico,credencial_autenticacion FROM usuario WHERE id_usuario=?",
                         user)
        if data is None:
            return {key: row[key] for key in ("id_usuario", "nombre", "correo_electronico")}

        name, address = clean(data.get("nombre"), 150, "Nombre"), email(data.get("correo"))
        changing_email = address != row["correo_electronico"]
        if changing_email:
            throttle(self.db, f"confirmar-contraseña:{user}", 900, 5)
            require(password_matches(data.get("contrasena"), row["credencial_autenticacion"]),
                    "Confirma tu contraseña para cambiar el correo.", 403)
        with self.db.transaction() as tx:
            current = tx.one("SELECT correo_electronico,credencial_autenticacion FROM usuario WHERE id_usuario=? FOR UPDATE",
                             user)
            require(current["correo_electronico"] == row["correo_electronico"] and
                    current["credencial_autenticacion"] == row["credencial_autenticacion"],
                    "La cuenta cambió. Vuelve a intentarlo.", 409)
            if changing_email:
                require(not tx.one("SELECT id_usuario FROM usuario WHERE correo_electronico=?", address),
                        "Ya existe una cuenta con ese correo.", 409)
            tx.execute("UPDATE usuario SET nombre=?,correo_electronico=? WHERE id_usuario=?", (name, address, user))
        return {"id_usuario": user, "nombre": name, "correo_electronico": address}

    def change_password(self, user, session, data):
        throttle(self.db, f"confirmar-contraseña:{user}", 900, 5)
        with self.db.transaction(write=False) as tx:
            row = tx.one("SELECT nombre,correo_electronico,credencial_autenticacion FROM usuario WHERE id_usuario=?", user)
        old = row["credencial_autenticacion"]
        require(password_matches(data.get("actual"), old), "La contraseña actual es incorrecta.", 403)
        password = checked_password(data.get("nueva"), row["nombre"], row["correo_electronico"])
        require(not password_matches(password, old), "La contraseña nueva debe ser distinta.")
        credential = new_password(password)
        with self.db.transaction() as tx:
            current = tx.one("SELECT nombre,correo_electronico,credencial_autenticacion FROM usuario WHERE id_usuario=?",
                             user)
            require(current == row, "La cuenta cambió. Vuelve a intentarlo.", 409)
            return self.issue_code(tx, "Contrasena", row["correo_electronico"], credential,
                                   binding=self.password_binding(user, session, row))

    def organizations(self, user):
        with self.db.transaction(write=False) as tx:
            return tx.all("""SELECT o.id_organizacion,o.nombre,m.rol FROM membresia_organizacion m JOIN
                organizacion o ON o.id_organizacion=m.id_organizacion_activa WHERE m.id_usuario=?
                ORDER BY o.nombre,o.id_organizacion""", user)

    def create_organization(self, user, data):
        name = clean(data.get("nombre"), 180, "Organización")
        with self.db.transaction() as tx:
            instant = now()
            org = tx.add("organizacion", nombre=name, fecha_creacion=instant)
            tx.add("membresia_organizacion", id_organizacion=org, id_usuario=user,
                   rol="Administrador", fecha_ingreso=instant)
            return org

    def members(self, user, org):
        with self.db.transaction(write=False) as tx:
            role_in(tx, org, user, ("Administrador", "GestorContratos"))
            return tx.all("""SELECT u.id_usuario,u.nombre,u.correo_electronico,m.rol
              FROM membresia_organizacion m JOIN usuario u ON u.id_usuario=m.id_usuario
              WHERE m.id_organizacion_activa=? ORDER BY u.nombre,u.id_usuario""", org)

    def change_member(self, user, org, target, data):
        role = data.get("rol")
        require("rol" in data and (role is None or role in ROLES), "Rol inválido.")
        with self.db.transaction() as tx:
            locked_org(tx, org)
            roles = ROLES if user == target and role is None else ("Administrador",)
            role_in(tx, org, user, roles)
            member = membership(tx, org, target)
            require(member, "Integrante no disponible.", 404)
            if member["rol"] == "Administrador" and role != "Administrador":
                count = tx.one("""SELECT COUNT(*) AS total FROM membresia_organizacion
                        WHERE id_organizacion_activa=? AND rol='Administrador'""", org)["total"]
                require(count > 1, "La organización debe conservar al menos un administrador.", 409)
            if role is None:
                tx.execute("UPDATE membresia_organizacion SET fecha_salida=? WHERE id_membresia=?",
                           (now(), member["id_membresia"]))
            else:
                tx.execute("UPDATE membresia_organizacion SET rol=? WHERE id_membresia=?",
                           (role, member["id_membresia"]))

    def membership_invitation(self, user, org, data):
        address, role = email(data.get("correo")), data.get("rol")
        require(role in ROLES, "Rol inválido.")
        token, instant = opaque_token(), now()
        with self.db.transaction() as tx:
            organization = locked_org(tx, org)
            role_in(tx, org, user, ("Administrador",))
            existing = tx.one("SELECT id_usuario FROM usuario WHERE correo_electronico=?", address)
            require(not existing or not membership(tx, org, existing["id_usuario"]), "Ese correo ya pertenece a la organización.", 409)
            tx.execute("""UPDATE invitacion_membresia SET estado=CASE WHEN fecha_expiracion<=? THEN 'Expirada' ELSE 'Revocada' END
                       WHERE id_organizacion=? AND correo_pendiente=?""", (instant, org, address))
            tx.add("invitacion_membresia", id_organizacion=org, id_invitador=user, correo_destino=address,
                   rol_propuesto=role, hash_token=token_hash(token), fecha_emision=instant,
                   fecha_expiracion=instant+timedelta(days=7), estado="Pendiente")
        return address, "Invitación a una organización en Quorum", (
            f"Te invitaron a {organization['nombre']}. Abre el enlace e inicia sesión o crea una cuenta con este correo.\n"
            + self.mailer.link("/invitacion", token))

    @staticmethod
    def pending_membership_invitation(tx, hashed, instant):
        invitation = tx.one("""SELECT * FROM invitacion_membresia WHERE hash_token=?
            AND estado='Pendiente' AND fecha_expiracion>?""", hashed, instant)
        require(invitation, "Invitación inválida o vencida.", 404)
        return invitation

    def membership_invitation_context(self, data):
        hashed = token_hash(data.get("token"))
        with self.db.transaction(write=False) as tx:
            invitation = self.pending_membership_invitation(tx, hashed, now())
            org = tx.one("SELECT nombre FROM organizacion WHERE id_organizacion=?", invitation["id_organizacion"])
            return {"correo": invitation["correo_destino"], "organizacion": org["nombre"]}

    def accept_membership(self, user, data):
        hashed = token_hash(data.get("token"))
        with self.db.transaction() as tx:
            draft = tx.one("SELECT id_organizacion FROM invitacion_membresia WHERE hash_token=?", hashed)
            require(draft, "Invitación inválida o vencida.", 404)
            org = draft["id_organizacion"]
            locked_org(tx, org)
            instant = now()
            invitation = self.pending_membership_invitation(tx, hashed, instant)
            account = tx.one("SELECT correo_electronico FROM usuario WHERE id_usuario=? FOR UPDATE", user)
            require(account["correo_electronico"] == invitation["correo_destino"],
                    "Inicia sesión con el correo al que se envió esta invitación.", 403)
            require(not membership(tx, org, user), "Ya perteneces a esta organización.", 409)
            tx.add("membresia_organizacion", id_usuario=user, id_organizacion=org,
                   rol=invitation["rol_propuesto"], fecha_ingreso=instant)
            tx.execute("""UPDATE invitacion_membresia SET estado='Aceptada',fecha_aceptacion=?,id_usuario_aceptante=?
                       WHERE id_invitacion_membresia=?""", (instant,user,invitation["id_invitacion_membresia"]))
            return org
