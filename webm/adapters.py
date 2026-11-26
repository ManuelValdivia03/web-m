"""Almacenamiento privado, correo y credenciales."""
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import ssl
from threading import BoundedSemaphore
from unicodedata import normalize
from urllib.parse import urlsplit

from .domain import RuleError, digest, require

PASSWORD_JOBS = BoundedSemaphore(2)


def opaque_token():
    return secrets.token_urlsafe(32)


def token_hash(token):
    require(isinstance(token, str) and re.fullmatch(r"[a-zA-Z0-9_-]{43}", token),
            "Enlace o sesión inválida.", 401)
    return digest(token.encode("ascii"))


def new_password(password):
    salt = secrets.token_bytes(16)
    return "scrypt-nfc$" + salt.hex() + "$" + password_key(password, salt).hex()


def password_key(password, salt):
    encoded = password.encode("utf-8")
    require(PASSWORD_JOBS.acquire(blocking=False), "Hay varias verificaciones en curso. Intenta de nuevo.", 503)
    try:
        return hashlib.scrypt(encoded, salt=salt, n=2**17, r=8, p=1, maxmem=192*1024**2)
    finally:
        PASSWORD_JOBS.release()


def password_matches(password, stored):
    if not isinstance(password, str) or len(password) > 512:
        return False
    scheme, salt, expected = stored.split("$") if stored else ("scrypt-nfc", "00"*16, "00"*64)
    if scheme == "scrypt-nfc":
        password = normalize("NFC", password)
    if len(password) > 128:
        return False
    try:
        actual = password_key(password, bytes.fromhex(salt))
    except UnicodeEncodeError:
        return False
    return bool(stored) and hmac.compare_digest(actual, bytes.fromhex(expected))


class Vault:
    def __init__(self, root):
        self.path = Path(root)
        self.path.mkdir(mode=0o700, exist_ok=True, parents=True)

    def put(self, value):
        reference = secrets.token_hex(24)
        path = self.path / reference
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        dir_fd = os.open(self.path, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        return reference, digest(value)

    def get(self, reference, expected):
        if not re.fullmatch(r"[a-f0-9]{48}", reference):
            raise RuleError("El archivo no está disponible.", 409)
        try:
            content = (self.path / reference).read_bytes()
        except OSError:
            raise RuleError("El archivo no está disponible.", 409) from None
        require(hmac.compare_digest(digest(content), expected), "Falló la verificación del archivo.", 409)
        return content


class Mailer:
    def __init__(self):
        self.public_url = os.environ["WEBM_URL"].rstrip("/")
        self.host = os.getenv("SMTP_HOST", "mail")
        self.port = int(os.getenv("SMTP_PORT", "1025"))
        self.mode = os.getenv("SMTP_MODE") or ("plain" if self.host == "mail" else "starttls")
        if self.mode not in ("starttls", "ssl", "plain"):
            raise ValueError("SMTP_MODE inválido.")
        self.sender = os.getenv("SMTP_FROM", "Quorum <quorum@example.test>")
        self.username = os.getenv("SMTP_USER")
        self.password = os.getenv("SMTP_PASSWORD")
        self.local_mail = (self.host == "mail" and self.port == 1025 and self.mode == "plain"
                           and urlsplit(self.public_url).hostname in {"localhost", "127.0.0.1", "::1"})

    def link(self, path, token=None):
        return self.public_url + path + ("#" + token if token else "")

    def send(self, destination, subject, body, attachments=()):
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self.sender, destination, subject
        message["Date"] = formatdate(usegmt=True)
        message["Message-ID"] = make_msgid()
        message.set_content(body)
        for filename, data in attachments:
            message.add_attachment(data, maintype="application", subtype="pdf", filename=filename)
        if self.username and not self.password:
            raise ValueError("Falta SMTP_PASSWORD.")
        if self.mode == "ssl":
            connection = smtplib.SMTP_SSL(self.host, self.port, timeout=8, context=ssl.create_default_context())
        else:
            connection = smtplib.SMTP(self.host, self.port, timeout=8)
        with connection:
            if self.mode == "starttls":
                connection.starttls(context=ssl.create_default_context())
            if self.username:
                connection.login(self.username, self.password)
            connection.send_message(message)
