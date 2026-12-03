"""Process-wide synchronization for PDFium calls."""

from threading import RLock

# PDFium is not thread-safe, even across separate PdfDocument instances.
PDFIUM_LOCK = RLock()


def render_page_image(page, **render_options):
    """Return an independent image. The caller holds the PDFium lock."""
    bitmap = page.render(**render_options)
    try:
        image = bitmap.to_pil()
        try:
            return image.copy()
        finally:
            image.close()
    finally:
        bitmap.close()
