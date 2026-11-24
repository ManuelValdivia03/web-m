"""Respaldo y restauración de los datos de Quorum en Docker Compose."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FILES = ("mysql.sql", "documentos.tar")
MYSQL = 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot --batch --skip-column-names webm'
DUMP = (
    'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --single-transaction '
    '--no-create-info --skip-triggers --skip-add-locks --skip-disable-keys --hex-blob '
    '--set-gtid-purged=OFF webm'
)
VAULT = "/data/private"


def checksum(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def run(*args, **streams):
    return subprocess.run(args, check=True, **streams).stdout


class Compose:
    def __init__(self, project, windows):
        self.project = project
        self.command = ["docker", "compose", "-p", project, "-f", "compose.yaml"]
        if windows:
            self.command += ["-f", "compose.windows.yaml"]

    def run(self, *args, **streams):
        return run(*self.command, *args, **streams)

    def db(self, command=MYSQL, *args, **streams):
        return self.run("exec", "-T", "db", "sh", "-c", command, "quorum", *args, **streams)

    def vault(self, command, **streams):
        return self.run("run", "--rm", "--no-deps", "-T", "--entrypoint", "sh",
                        "app", "-ec", command, **streams)

    def check_ready(self):
        running = self.run("ps", "--status", "running", "--services", stdout=subprocess.PIPE)
        services = set(running.decode().split())
        if services & {"app", "web"}:
            raise ValueError("Detén los servicios web y app antes de continuar.")
        if "db" not in services:
            raise ValueError("Inicia el servicio db y espera a que esté listo.")

    def check_empty(self):
        query = "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA='webm'"
        tables = self.db(MYSQL + ' -e "$1"', query, stdout=subprocess.PIPE).decode().split()
        if not {"contrato", "organizacion", "usuario", "evento_auditoria"} <= set(tables):
            raise ValueError("La base de datos de destino debe tener el esquema inicializado.")
        for table in tables:
            if not table.isascii() or not table.replace("_", "").isalnum():
                raise ValueError("La base de datos contiene una tabla con nombre inesperado.")
        query = " UNION ALL ".join(f"(SELECT 1 FROM `{table}` LIMIT 1)" for table in tables)
        if self.db(MYSQL + ' -e "$1"', query, stdout=subprocess.PIPE).strip():
            raise ValueError("La base de datos de destino contiene registros. Usa un proyecto nuevo.")
        if self.vault(f"ls -A {VAULT}", stdout=subprocess.PIPE).strip():
            raise ValueError("El volumen privado de destino contiene archivos. Usa un proyecto nuevo.")


def backup(compose, destination):
    if destination.exists():
        raise ValueError("Selecciona una carpeta nueva para el respaldo.")
    compose.check_ready()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="quorum-", dir=destination.parent) as temp:
        staging = Path(temp) / "datos"
        staging.mkdir(mode=0o700)
        with (staging / FILES[0]).open("wb") as sql:
            compose.db(DUMP, stdout=sql)
        with (staging / FILES[1]).open("wb") as documents:
            compose.vault(f"tar -C {VAULT} -cf - .", stdout=documents)
        manifest = {"version": 1, "proyecto": compose.project,
                    "sha256": {name: checksum(staging / name) for name in FILES}}
        (staging / "respaldo.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        staging.rename(destination)


def restore(compose, source):
    manifest = json.loads((source / "respaldo.json").read_text(encoding="utf-8"))
    if manifest["version"] != 1 or not manifest["proyecto"] or manifest["proyecto"] == compose.project:
        raise ValueError("Usa un respaldo compatible y un proyecto Compose distinto al de origen.")
    for name in FILES:
        if checksum(source / name) != manifest["sha256"][name]:
            raise ValueError(f"La huella SHA-256 de {name} no coincide.")
    compose.check_ready()
    compose.check_empty()
    with (source / FILES[1]).open("rb") as documents:
        compose.vault(f"umask 077; tar -C {VAULT} --no-same-owner --no-same-permissions -xf -", stdin=documents)
    with (source / FILES[0]).open("rb") as sql:
        compose.db(stdin=sql)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accion", choices=("crear", "restaurar"))
    parser.add_argument("carpeta", type=Path, help="Carpeta del respaldo")
    parser.add_argument("--proyecto", required=True, help="Nombre del proyecto de Docker Compose")
    parser.add_argument("--windows", action="store_true", help="Usar también compose.windows.yaml")
    args = parser.parse_args()
    compose = Compose(args.proyecto, args.windows)
    try:
        action = backup if args.accion == "crear" else restore
        action(compose, args.carpeta)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        print(f"No se completó la operación. {error}", file=sys.stderr)
        return 1
    print(f"Operación completada. {args.carpeta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
