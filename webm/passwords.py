"""Política para establecer contraseñas de cuentas."""
from pathlib import Path
from unicodedata import normalize

from .domain import require

MIN_LENGTH = 15
MAX_LENGTH = 128
COMMON_PASSWORDS = frozenset(Path(__file__).with_name("common-passwords.txt").read_text(encoding="utf-8").splitlines())


def checked_password(value, name, address):
    require(isinstance(value, str) and len(value) <= MAX_LENGTH * 4,
            f"La contraseña debe tener entre {MIN_LENGTH} y {MAX_LENGTH} caracteres.")
    value = normalize("NFC", value)
    require(MIN_LENGTH <= len(value) <= MAX_LENGTH,
            f"La contraseña debe tener entre {MIN_LENGTH} y {MAX_LENGTH} caracteres.")
    require(all(character.isprintable() or character == " " for character in value),
            "La contraseña contiene caracteres invisibles o de control.")
    candidate = value.strip().casefold()
    local = address.split("@", 1)[0]
    require(candidate and candidate not in COMMON_PASSWORDS and
            candidate not in {normalize("NFC", part).casefold() for part in (name, address, local)} and
            len(set(candidate)) > 1,
            "Elige otra contraseña. Esta es común o fácil de adivinar.")
    return value
