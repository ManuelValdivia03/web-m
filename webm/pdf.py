"""Validación, vista previa, composición, firma CMS y comprobante PDF."""
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import re
import subprocess
import unicodedata

import fitz
from PIL import Image
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization import pkcs7
from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, ByteStringObject, DictionaryObject, NameObject,
                           NumberObject, TextStringObject)

from .domain import RuleError, require

MAX_PDF = 10 * 1024 * 1024
SIGNATURE_PLACEHOLDER = b"\xda" * 16384
BYTE_RANGE_PLACEHOLDER = [0, 1111111111, 2222222222, 3333333333]


def pdf_document(blob):
    try:
        require(blob.startswith(b"%PDF-") and b"%%EOF" in blob[-2048:], "El archivo debe ser un PDF válido.")
        pdf = fitz.open(stream=blob, filetype="pdf")
        if pdf.is_repaired or pdf.needs_pass or not 1 <= len(pdf) <= 250:
            pdf.close()
            raise RuleError("El PDF debe tener entre 1 y 250 páginas, sin contraseña ni daños.")
        return pdf
    except (ValueError, RuntimeError):
        raise RuleError("El archivo debe ser un PDF válido.") from None


def dimensions(blob):
    require(len(blob) <= MAX_PDF, "El PDF supera el límite de 10 MB.", 413)
    with pdf_document(blob) as pdf:
        sizes = [(page.rect.width, page.rect.height) for page in pdf]
        require(all(1 <= w <= 14400 and 1 <= h <= 14400 for w, h in sizes),
                "El PDF contiene una página de tamaño inválido.")
        return sizes


def preview(blob, page_number):
    with pdf_document(blob) as pdf:
        require(1 <= page_number <= len(pdf), "Página inexistente.", 404)
        page = pdf[page_number - 1]
        scale = min(2.0, 1250 / max(page.rect.width, page.rect.height))
        return page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")


def render_strokes(strokes):
    require(isinstance(strokes, list) and 0 < len(strokes) <= 200, "Dibuja tu firma antes de confirmar.")
    from PIL import ImageDraw
    image = Image.new("RGBA", (900, 300))
    draw = ImageDraw.Draw(image)
    count = 0
    for stroke in strokes:
        require(isinstance(stroke, list) and stroke, "Trazo inválido.")
        count += len(stroke)
        require(count <= 6000, "La firma contiene demasiados puntos.")
        points = []
        for point in stroke:
            require(isinstance(point, list) and len(point) == 2 and
                    all(type(n) in (int, float) and 0 <= n <= 1 and math.isfinite(n) for n in point),
                    "Trazo inválido.")
            points.append((round(5 + point[0]*889), round(5 + point[1]*289)))
        color = (19, 32, 70, 255)
        x, y = points[0]
        draw.ellipse((x-2, y-2, x+2, y+2), fill=color)
        draw.line(points, fill=color, width=5, joint="curve")
    bounds = image.getbbox()
    require(bounds and bounds[2] - bounds[0] >= 12 and bounds[3] - bounds[1] >= 8, "Dibuja una firma visible.")
    output = BytesIO()
    image.crop(bounds).save(output, format="PNG")
    return output.getvalue()


def embed_text(page, rect, value):
    # Una fuente con Unicode conserva nombres y textos del documento.
    writer = fitz.TextWriter(page.rect)
    font = fitz.Font("helv")
    normalized = " ".join(value.split())
    # Se ajusta el tamaño para cubrir el valor completo, con salto de línea.
    low, high = 0.1, min(14.0, rect.height * 0.66)
    for _ in range(12):
        size = (low + high) / 2
        candidate = fitz.TextWriter(page.rect)
        overflow = candidate.fill_textbox(rect, normalized, font=font, fontsize=size)
        if overflow:
            high = size
        else:
            low, writer = size, candidate
    writer.write_text(page, color=(0.08, 0.12, 0.24))


def compose(original, fields, signatures):
    with pdf_document(original) as source, fitz.open() as result:
        source.bake(annots=True, widgets=True)
        for original_page in source:
            page = result.new_page(width=original_page.rect.width, height=original_page.rect.height)
            if original_page.get_contents():
                # show_pdf_page respeta CropBox, pero el origen de la fuente es sin rotar.
                original_page.remove_rotation()
                page.show_pdf_page(page.rect, source, original_page.number)
            for field in fields:
                if field["pagina"] != page.number + 1:
                    continue
                x, y, w, h = (float(field[n]) for n in ("x", "y", "ancho", "alto"))
                rect = fitz.Rect(x, y, x+w, y+h)
                if field["tipo"] == "Firma":
                    page.insert_image(rect, stream=signatures[field["id_participante"]])
                else:
                    embed_text(page, rect, field["valor_configurado"])
        return result.tobytes(garbage=4, deflate=True)


class PdfSigner:
    def __init__(self, key_path, cert_path, password=None):
        self.cert_path = Path(cert_path)
        self.cert = x509.load_pem_x509_certificate(self.cert_path.read_bytes())
        self.key = serialization.load_pem_private_key(Path(key_path).read_bytes(), password=password)
        require(self.key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
                == self.cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo),
                "El certificado no corresponde a la clave de la plataforma.")

    def sign(self, original):
        instant = datetime.now(timezone.utc)
        require(self.cert.not_valid_before_utc <= instant < self.cert.not_valid_after_utc,
                "El certificado de plataforma está fuera de vigencia.", 409)
        writer = PdfWriter(clone_from=BytesIO(original))
        placeholder = writer._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/Sig"),
            NameObject("/Filter"): NameObject("/Adobe.PPKLite"),
            NameObject("/SubFilter"): NameObject("/adbe.pkcs7.detached"),
            NameObject("/ByteRange"): ArrayObject([NumberObject(n) for n in BYTE_RANGE_PLACEHOLDER]),
            NameObject("/Contents"): ByteStringObject(SIGNATURE_PLACEHOLDER),
            NameObject("/M"): TextStringObject(instant.strftime("D:%Y%m%d%H%M%SZ")),
            NameObject("/Reason"): TextStringObject("Cierre documental de Foliario"),
        }))
        first_page = writer.pages[0]
        field = writer._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/FT"): NameObject("/Sig"), NameObject("/T"): TextStringObject("Firma de plataforma Foliario"),
            NameObject("/Rect"): ArrayObject([NumberObject(0) for _ in range(4)]),
            NameObject("/P"): first_page.indirect_reference, NameObject("/V"): placeholder,
            NameObject("/F"): NumberObject(132),
        }))
        first_page[NameObject("/Annots")] = ArrayObject([field])
        writer.root_object[NameObject("/AcroForm")] = writer._add_object(DictionaryObject({
            NameObject("/Fields"): ArrayObject([field]), NameObject("/SigFlags"): NumberObject(3),
        }))
        buffer = BytesIO()
        writer.write(buffer)
        value = buffer.getvalue()
        reserved = re.search(rb"<(?:da){16384}>", value, re.IGNORECASE)
        range_pattern = b"[ 0 1111111111 2222222222 3333333333 ]"
        require(reserved and value.count(range_pattern) == 1, "No se pudo preparar la firma PDF.", 500)
        start, end = reserved.span()
        positions = f"[ 0 {start} {end} {len(value)-end} ]".encode()
        require(len(positions) <= len(range_pattern), "El documento es demasiado grande para la firma.", 500)
        value = value.replace(range_pattern, positions.ljust(len(range_pattern), b" "), 1)
        payload = value[:start] + value[end:]
        signed = pkcs7.PKCS7SignatureBuilder().set_data(payload).add_signer(
            self.cert, self.key, hashes.SHA256()
        ).sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary])
        encoded = signed.hex().encode()
        require(len(encoded) <= end - start - 2, "El certificado excede la reserva de firma PDF.", 500)
        result = value[:start+1] + encoded.ljust(end-start-2, b"0") + value[end-1:]
        self.verify(result, start, end)
        return result

    def verify(self, final, start, end):
        with TemporaryDirectory() as directory:
            files = Path(directory)
            (files / "bytes").write_bytes(final[:start] + final[end:])
            (files / "cms").write_bytes(bytes.fromhex(final[start+1:end-1].decode()))
            output = subprocess.run(
                ["openssl", "cms", "-verify", "-binary", "-inform", "DER", "-nointern", "-noverify",
                 "-certfile", str(self.cert_path.resolve()), "-in", str(files / "cms"),
                 "-content", str(files / "bytes"), "-out", str(files / "verified")],
                capture_output=True, timeout=15, check=False,
            )
            require(output.returncode == 0, "No se pudo verificar la firma de plataforma.", 500)


PUBLIC_EVENTS = {
    "Creacion": "Se creó la versión del contrato.",
    "Inicio": "Se inició el flujo secuencial.",
    "FirmaConfirmada": "Un participante confirmó su firma manuscrita.",
    "Finalizacion": "Se generó el PDF final firmado con el certificado de plataforma.",
}


def audit_pdf(contract, original_hash, final_hash, events, participants):
    with fitz.open() as pdf:
        page = None
        y = 0

        def line(text, size=11):
            nonlocal page, y
            if page is None or y > 770:
                page = pdf.new_page(width=595, height=842)
                y = 57
                if len(pdf) > 1:
                    page.insert_text((48, y), "Foliario  /  Comprobante de auditoría", fontsize=12)
                    y += 27
            page.insert_text((48, y), text, fontsize=size, color=(.09, .15, .26))
            y += size + 8

        def wrapped(text, count=80):
            from textwrap import wrap
            # win-ansi admite el alfabeto latino de la plantilla.
            for item in wrap(unicodedata.normalize("NFC", text), count):
                line(item)

        last = events[-1]
        line("Foliario", 16)
        line("Comprobante de auditoría", 25)
        wrapped(contract["titulo"])
        line(f"Contrato {contract['id_contrato']}  |  Organización {contract['id_organizacion']}")
        line(f"Cierre UTC: {last['fecha_hora'].isoformat(timespec='microseconds')}Z")
        line("")
        line("Integridad de documentos (SHA-256)", 14)
        line("PDF original")
        line(original_hash.hex(), 10)
        line("PDF final con firma X.509 de plataforma")
        line(final_hash.hex(), 10)
        line(f"Corte de la cadena: evento {last['secuencia']}")
        line(last["hash_actual"].hex(), 10)
        line("")
        line("Confirmaciones", 14)
        for part in participants:
            wrapped(f"{part['orden_firma']}. {part['nombre']} | {part['correo_electronico']}")
            line(f"Confirmación UTC: {part['fecha_confirmacion']}Z")
            line("SHA-256 de la firma manuscrita:")
            line(part["hash_firma_visual"].hex(), 10)
        line("")
        line("Eventos del flujo", 14)
        for event in events:
            if description := PUBLIC_EVENTS.get(event["tipo_evento"]):
                date = event["fecha_hora"]
                line(f"{event['secuencia']}  |  {str(date)} UTC")
                wrapped(description)
        line("")
        wrapped("La firma manuscrita corresponde al participante. La firma criptográfica del PDF "
                "final corresponde a la plataforma. Conserva este comprobante para comparar el corte de la cadena.")
        return pdf.tobytes(garbage=4, deflate=True)
