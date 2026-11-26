"""Políticas de dominio y representación verificable de la auditoría."""
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import math
import re

ACTIVE = ("PendienteFirma", "EnProceso")
ROLES = ("Administrador", "GestorContratos", "Miembro")
ZERO = bytes(32)
MAX_ID = 2**63 - 1


class RuleError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def require(condition, message, status=422):
    if not condition:
        raise RuleError(message, status)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def digest(value):
    return hashlib.sha256(value).digest()


def clean(value, length, label, required=True, multiline=False):
    require(isinstance(value, str) and
            all(c.isprintable() or (multiline and c in "\r\n\t") for c in value), f"{label}: valor inválido.")
    value = value.strip()
    require((value or not required) and len(value) <= length,
            f"{label}: captura un valor válido de hasta {length} caracteres.")
    return value


def valid_id(value):
    return type(value) is int and 1 <= value <= MAX_ID


def email(value):
    value = clean(value, 254, "Correo")
    local, sep, host = value.lower().rpartition("@")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise RuleError("Correo inválido.") from None
    require(sep and len(local) <= 64 and len(local + "@" + host) <= 254
            and re.fullmatch(r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*", local)
            and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host),
            "Correo inválido.")
    return f"{local}@{host}"


def can_manage(role, user, contract):
    return role == "Administrador" or (role == "GestorContratos" and contract["id_responsable"] == user)


def active_signer(contract, participants):
    if contract["estado"] in ACTIVE:
        return next((p for p in participants if p["estado_participacion"] == "Pendiente"), None)
    return None


def get_rectangle(field, pages):
    page = field.get("pagina")
    require(type(page) is int and 1 <= page <= len(pages), "Página del campo inválida.")
    coords = []
    for key in ("x", "y", "ancho", "alto"):
        value = field.get(key)
        require(type(value) in (int, float) and 0 <= value <= 14400 and math.isfinite(value),
                "Coordenadas del campo inválidas.")
        coords.append(round(value, 4))
    x, y, width, height = coords
    page_width, page_height = pages[page - 1]
    require(width > 0 and height > 0 and x + width <= page_width + 0.0001
            and y + height <= page_height + 0.0001, "El campo debe quedar dentro de la página.")
    return coords


def packed_ip(address):
    try:
        return ipaddress.ip_address(address).packed if address else None
    except ValueError:
        return None


def canonical_json(data):
    # El catálogo usa claves ASCII, cadenas, enteros seguros, booleanos y null.
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def audit_hash(event):
    data = event["datos_evento"]
    if isinstance(data, str):
        data = json.loads(data)
    timestamp = event["fecha_hora"]
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp)
    values = (event["id_contrato"], event["id_organizacion"], event["secuencia"], event["tipo_evento"],
              event["tipo_actor"], event["id_usuario_actor"], event["id_participante_actor"],
              timestamp.isoformat(timespec="microseconds") + "Z", event["direccion_ip"], canonical_json(data))
    encoded = bytearray(b"WEBM-AUDIT-v1" + event["hash_anterior"])
    for value in values:
        if value is None:
            encoded += b"N"
            continue
        payload = value if isinstance(value, bytes) else str(value).encode("utf-8")
        encoded += b"V" + len(payload).to_bytes(4, "big") + payload
    return digest(encoded)


def event_record(contract, previous, kind, actor, ip=None, **data):
    actor_type, actor_id = actor
    record = dict(
        id_contrato=contract["id_contrato"], id_organizacion=contract["id_organizacion"],
        secuencia=previous["secuencia"] + 1 if previous else 1, tipo_evento=kind, tipo_actor=actor_type,
        id_usuario_actor=actor_id if actor_type == "Usuario" else None,
        id_participante_actor=actor_id if actor_type == "Externo" else None, fecha_hora=now(),
        direccion_ip=packed_ip(ip), datos_evento=canonical_json(data),
        hash_anterior=previous["hash_actual"] if previous else ZERO, version_canonica=1,
    )
    record["hash_actual"] = audit_hash(record)
    return record


def verify_chain(events, anchor=None, contract=None):
    if not events:
        return False, None
    previous = ZERO
    for index, event in enumerate(events, 1):
        if (event["secuencia"] != index or event["hash_anterior"] != previous
                or event["version_canonica"] != 1
                or (contract and (event["id_contrato"] != contract["id_contrato"]
                                  or event["id_organizacion"] != contract["id_organizacion"]))
                or audit_hash(event) != event["hash_actual"]):
            return False, index
        previous = event["hash_actual"]
    if anchor and (len(events) < anchor[0] or events[anchor[0] - 1]["hash_actual"].hex() != anchor[1]):
        return False, anchor[0]
    return True, None
