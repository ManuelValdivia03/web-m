"""Consultas de reportes de firmas; lectura sin modificar documentos ni auditoría."""
from datetime import date, datetime, time, timedelta
import re

from .accounts import role_in
from .db import date_string
from .domain import require


class Reports:
    """Reportes acotados a la organización y los permisos efectivos."""

    def __init__(self, db):
        self.db = db

    @staticmethod
    def _signers(tx, org, requester, role):
        if role == "Miembro":
            person = tx.one(
                "SELECT id_usuario,nombre,correo_electronico FROM usuario WHERE id_usuario=?",
                requester)
            return [person] if person else []

        # Los firmantes históricos siguen visibles a los responsables autorizados,
        # incluso cuando ya no pertenezcan a la organización.
        return tx.all("""
            SELECT DISTINCT u.id_usuario,u.nombre,u.correo_electronico
            FROM contrato c
            JOIN participante_firma p ON p.id_contrato=c.id_contrato
            JOIN firma_confirmada f ON f.id_participante=p.id_participante
            JOIN usuario u ON u.id_usuario=p.id_usuario
            WHERE c.id_organizacion=? AND p.tipo_participante='Interno'
              AND (?='Administrador' OR
                   (?='GestorContratos' AND c.id_responsable=?))
            ORDER BY u.nombre,u.id_usuario
        """, org, role, role, requester)

    def signers(self, org, requester):
        with self.db.transaction(write=False) as tx:
            role = role_in(tx, org, requester)
            return self._signers(tx, org, requester, role)

    @staticmethod
    def _date(value, label):
        require(isinstance(value, str) and
                re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value),
                f"{label}: usa el formato AAAA-MM-DD.")
        try:
            return date.fromisoformat(value)
        except ValueError:
            require(False, f"{label}: fecha inválida.")

    def signed(self, org, requester, user_id, start, end):
        first, last = self._date(start, "Desde"), self._date(end, "Hasta")
        require(first <= last, "La fecha inicial no puede ser posterior a la final.")
        lower = datetime.combine(first, time.min)
        upper = datetime.combine(last + timedelta(days=1), time.min)
        with self.db.transaction(write=False) as tx:
            role = role_in(tx, org, requester)
            allowed = self._signers(tx, org, requester, role)
            chosen = next((item for item in allowed if item["id_usuario"] == user_id), None)
            require(chosen, "Firmante inexistente o sin acceso.", 404)
            rows = tx.all("""
                SELECT c.id_contrato,c.titulo,c.estado,
                       p.nombre AS nombre_al_firmar,
                       f.fecha_confirmacion AS fecha_firma
                FROM contrato c
                JOIN participante_firma p ON p.id_contrato=c.id_contrato
                JOIN firma_confirmada f ON f.id_participante=p.id_participante
                WHERE c.id_organizacion=? AND p.id_usuario=?
                  AND p.tipo_participante='Interno'
                  AND f.fecha_confirmacion>=? AND f.fecha_confirmacion<?
                  AND (?='Administrador' OR
                       (?='GestorContratos' AND c.id_responsable=?) OR
                       (?='Miembro' AND p.id_usuario=?))
                ORDER BY f.fecha_confirmacion DESC,c.id_contrato DESC
            """, org, user_id, lower, upper, role, role, requester, role, requester)
            for row in rows:
                row["fecha_firma"] = date_string(row["fecha_firma"])
            return {
                "usuario": chosen, "desde": first.isoformat(), "hasta": last.isoformat(),
                "total": len(rows), "contratos": rows,
            }
