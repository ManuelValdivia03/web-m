"""Conexiones y transacciones del adaptador SQL."""
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import os
import sqlite3


class Transaction:
    def __init__(self, connection, sqlite):
        self.connection = connection
        self.sqlite = sqlite

    def execute(self, sql, values=()):
        if self.sqlite:
            plain = tuple(value.isoformat(" ", timespec="microseconds") if isinstance(value, datetime) else value
                          for value in values)
            return self.connection.execute(sql.replace(" FOR UPDATE", ""), plain)
        cursor = self.connection.cursor()
        cursor.execute(sql.replace("?", "%s"), values)
        return cursor

    def one(self, sql, *values):
        row = self.execute(sql, values).fetchone()
        return dict(row) if row is not None else None

    def all(self, sql, *values):
        return [dict(row) for row in self.execute(sql, values).fetchall()]

    def add(self, table, **columns):
        fields = ", ".join(columns)
        parameters = ", ".join("?" for _ in columns)
        return self.execute(f"INSERT INTO {table} ({fields}) VALUES ({parameters})",
                            tuple(columns.values())).lastrowid


class Database:
    def __init__(self):
        self.sqlite_path = os.getenv("WEBM_SQLITE_DEV")
        self.sqlite = bool(self.sqlite_path)

    def connect(self):
        if self.sqlite:
            connection = sqlite3.connect(self.sqlite_path, timeout=15, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            return connection
        import pymysql
        return pymysql.connect(
            host=os.getenv("MYSQL_HOST", "db"), port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER", "webm"), password=os.environ["MYSQL_PASSWORD"],
            database=os.getenv("MYSQL_DATABASE", "webm"), charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor, autocommit=False,
            init_command="SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED",
            connect_timeout=5, read_timeout=20, write_timeout=20,
        )

    @contextmanager
    def transaction(self, write=True):
        connection = self.connect()
        try:
            if self.sqlite:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            else:
                connection.begin()
            yield Transaction(connection, self.sqlite)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def init(self):
        schema = Path(__file__).with_name("schema.sql").read_text()
        replacements = {
            "@PK@": "INTEGER PRIMARY KEY AUTOINCREMENT" if self.sqlite else "BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY",
            "@ID@": "INTEGER" if self.sqlite else "BIGINT UNSIGNED",
            "@EXACT@": "" if self.sqlite else "COLLATE utf8mb4_0900_bin",
            "@ENGINE@": "" if self.sqlite else "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci",
        }
        for token, value in replacements.items():
            schema = schema.replace(token, value)
        with self.transaction() as tx:
            for statement in schema.split(";"):
                if statement.strip():
                    tx.execute(statement)
            if self.sqlite:
                for action in ("UPDATE", "DELETE"):
                    tx.execute(f"""CREATE TRIGGER IF NOT EXISTS auditoria_{action} BEFORE {action}
                        ON evento_auditoria BEGIN SELECT RAISE(ABORT, 'Registro de solo inserción'); END""")


def date_string(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.isoformat(timespec="microseconds") + "Z"
