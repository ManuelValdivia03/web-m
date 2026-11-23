"""Adaptador de salida para documentos."""
from concurrent.futures import ThreadPoolExecutor

from . import pdf


class Documents:
    def __init__(self, signer):
        # Todos los objetos MuPDF se crean y consumen en el mismo hilo.
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="webm-pdf")
        self.sign = signer.sign

    def dimensions(self, blob):
        return self.worker.submit(pdf.dimensions, blob).result()

    def preview(self, blob, number):
        return self.worker.submit(pdf.preview, blob, number).result()

    def compose(self, original, fields, signatures):
        return self.worker.submit(pdf.compose, original, fields, signatures).result()

    def audit_pdf(self, contract, original_hash, final_hash, events, participants):
        return self.worker.submit(pdf.audit_pdf, contract, original_hash, final_hash, events, participants).result()

    def close(self):
        self.worker.shutdown()

    render_strokes = staticmethod(pdf.render_strokes)
