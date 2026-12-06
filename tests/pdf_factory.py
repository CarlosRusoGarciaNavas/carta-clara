"""Build minimal, deterministic PDFs for tests (fictional text, no personal data)."""

import zlib


def _escape(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return escaped.encode("cp1252")


def _build(objects: list[bytes]) -> bytes:
    """Serialize `objects` (object 1 must be the catalog) with a valid xref table."""
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def _stream(content: bytes, extra: bytes = b"") -> bytes:
    return b"<< /Length %d %s>>\nstream\n" % (len(content), extra) + content + b"\nendstream"


def _document(page_bodies: list[tuple[bytes, bytes]]) -> bytes:
    """Build a PDF from (resources, content stream) pairs, one per page.

    Layout: 1 catalog, 2 pages, 3 font, 4 image, then a page and its content per page.
    """
    n = len(page_bodies)
    page_ids = [5 + 2 * i for i in range(n)]
    kids = b" ".join(b"%d 0 R" % pid for pid in page_ids)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        _stream(
            b"\x80\x40\x80\x40",
            b"/Type /XObject /Subtype /Image /Width 2 /Height 2 "
            b"/ColorSpace /DeviceGray /BitsPerComponent 8 ",
        ),
    ]
    for pid, (resources, content) in zip(page_ids, page_bodies, strict=True):
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources %s /Contents %d 0 R >>" % (resources, pid + 1)
        )
        objects.append(_stream(content))
    return _build(objects)


def make_text_pdf(pages: list[list[str]]) -> bytes:
    """A PDF with a text layer: each page is a list of lines."""
    bodies = []
    for lines in pages:
        content = b"BT /F1 11 Tf 14 TL 50 800 Td\n"
        content += b"".join(b"(%s) Tj T*\n" % _escape(line) for line in lines)
        content += b"ET"
        bodies.append((b"<< /Font << /F1 3 0 R >> >>", content))
    return _document(bodies)


def make_text_pdf_with_rotated_margin(lines: list[str], margin_lines: list[str]) -> bytes:
    """A one-page PDF with horizontal text and a band rotated 90° in the left margin.

    Like the verification band that electronic offices print along the page edge.
    """
    content = b"BT /F1 11 Tf 14 TL 50 800 Td\n"
    content += b"".join(b"(%s) Tj T*\n" % _escape(line) for line in lines)
    content += b"ET\n"
    for offset, line in enumerate(margin_lines):
        content += b"BT /F1 8 Tf 0 1 -1 0 %d 100 Tm (%s) Tj ET\n" % (
            20 + 10 * offset,
            _escape(line),
        )
    return _document([(b"<< /Font << /F1 3 0 R >> >>", content)])


_FULL_PAGE_IMAGE = b"q 595 0 0 842 0 0 cm /Im1 Do Q\n"
_LOGO_IMAGE = b"q 60 0 0 60 50 760 cm /Im1 Do Q\n"
_FONT_AND_IMAGE = b"<< /Font << /F1 3 0 R >> /XObject << /Im1 4 0 R >> >>"


def _text(lines: list[str], *, invisible: bool = False) -> bytes:
    mode = b"3 Tr " if invisible else b""
    content = b"BT /F1 11 Tf 14 TL %s50 740 Td\n" % mode
    content += b"".join(b"(%s) Tj T*\n" % _escape(line) for line in lines)
    return content + b"ET"


def make_image_pdf(n_pages: int = 1) -> bytes:
    """A PDF whose pages only contain a full-page image: no text layer, like a scan."""
    body = (b"<< /XObject << /Im1 4 0 R >> >>", _FULL_PAGE_IMAGE)
    return _document([body] * n_pages)


def _ocr_scan_page(lines: list[str]) -> tuple[bytes, bytes]:
    return (_FONT_AND_IMAGE, _FULL_PAGE_IMAGE + _text(lines, invisible=True))


def make_ocr_scan_pdf(lines: list[str]) -> bytes:
    """A one-page scan with an invisible OCR text layer over a full-page image (Adobe Scan)."""
    return _document([_ocr_scan_page(lines)])


def make_text_then_scan_pdf(text_lines: list[str], scan_lines: list[str]) -> bytes:
    """A two-page PDF: a page with a real text layer, then an OCR-scanned page."""
    return _document([(_FONT_AND_IMAGE, _text(text_lines)), _ocr_scan_page(scan_lines)])


def make_text_pdf_with_logo(lines: list[str]) -> bytes:
    """A one-page PDF with a text layer and a small logo image, like a letterhead."""
    return _document([(_FONT_AND_IMAGE, _LOGO_IMAGE + _text(lines))])


def _compressed_page(chunk: bytes, repeat: int) -> bytes:
    """A one-page PDF whose content is `chunk` repeated; compressed without building it whole."""
    compressor = zlib.compressobj(9)
    content = b"".join(compressor.compress(chunk) for _ in range(repeat)) + compressor.flush()
    return _build(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << >> "
            b"/Contents 4 0 R >>",
            _stream(content, b"/Filter /FlateDecode "),
        ]
    )


def make_slow_pdf() -> bytes:
    """About 20 KB that keep the parser busy for a long time: millions of empty operators."""
    return _compressed_page(b"q Q\n" * 10_000, 500)


def make_expanding_pdf() -> bytes:
    """About 600 KB that expand to 600 MB of blanks."""
    return _compressed_page(b" " * 1_000_000, 600)
