"""Tests for ingestion (step 1): pasted text, PDFs with a text layer, limits and normalization."""

import pytest
from pdf_factory import (
    make_image_pdf,
    make_ocr_scan_pdf,
    make_text_pdf,
    make_text_pdf_with_logo,
    make_text_pdf_with_rotated_margin,
    make_text_then_scan_pdf,
)

from carta_clara.ingest import (
    EmptyText,
    FileTooLarge,
    IngestError,
    IngestLimits,
    InvalidPdf,
    ScannedPdfNotSupported,
    TextTooLong,
    TooManyPages,
    from_pdf,
    from_text,
    normalize,
)
from carta_clara.schemas import SourceKind

# Fictional letter text, no personal data.
PAGE_1 = [
    "AYUNTAMIENTO DE [MUNICIPIO_1]",
    "Expediente [EXPEDIENTE_1]. SANCION: 100 EUR.",
    "Podra abonarla con el 50% de bonifica-",
    "cion en el plazo de 20 dias naturales.",
    "Pagina 1 de 2",
]
PAGE_2 = [
    "AYUNTAMIENTO DE [MUNICIPIO_1]",
    "Puede presentar alegaciones en el plazo de veinte dias.",
    "Pagina 2 de 2",
]


# --- PDF ----------------------------------------------------------------------------------


def test_text_pdf_is_extracted_and_normalized() -> None:
    document = from_pdf(make_text_pdf([PAGE_1, PAGE_2]))

    assert document.source == SourceKind.PDF
    assert document.page_count == 2
    assert "Expediente [EXPEDIENTE_1]. SANCION: 100 EUR." in document.text
    assert "con el 50% de bonificacion en el plazo" in document.text
    assert "Puede presentar alegaciones en el plazo de veinte dias." in document.text


def test_repeated_header_and_footer_are_kept_only_on_first_page() -> None:
    text = from_pdf(make_text_pdf([PAGE_1, PAGE_2])).text

    assert text.count("AYUNTAMIENTO DE [MUNICIPIO_1]") == 1
    assert text.startswith("AYUNTAMIENTO DE [MUNICIPIO_1]")
    assert "Pagina 1 de 2" in text
    assert "Pagina 2 de 2" not in text


def test_lines_not_repeated_on_every_page_are_kept() -> None:
    text = from_pdf(make_text_pdf([["Primera linea", "Fin A"], ["Otra linea", "Fin B"]])).text

    assert text.split("\n") == ["Primera linea", "Fin A", "", "Otra linea", "Fin B"]


def test_page_numbers_count_as_the_same_footer() -> None:
    bodies = ["Primer apartado", "Segundo apartado", "Tercer apartado"]
    pages = [[body, f"Página {n} de 3"] for n, body in enumerate(bodies, start=1)]

    text = from_pdf(make_text_pdf(pages)).text

    assert text.split("\n") == [
        "Primer apartado",
        "Página 1 de 3",
        "",
        "Segundo apartado",
        "",
        "Tercer apartado",
    ]


@pytest.mark.parametrize(
    "footers",
    [
        ["Pág. 1/2", "Pág. 2/2"],
        ["Hoja 1", "Hoja 2"],
        ["1 de 2", "2 de 2"],
        ["Expediente [EXPEDIENTE_1] - Página 1 de 2", "Expediente [EXPEDIENTE_1] - Página 2 de 2"],
    ],
)
def test_page_numbering_formats_are_stripped(footers: list[str]) -> None:
    pages = [["Primer apartado", footers[0]], ["Segundo apartado", footers[1]]]

    text = from_pdf(make_text_pdf(pages)).text

    assert footers[0] in text
    assert footers[1] not in text


def test_lines_differing_only_in_other_numbers_are_kept() -> None:
    pages = [
        ["Expediente 123", "Primer apartado", "SANCION: 100 EUR"],
        ["Expediente 456", "Segundo apartado", "SANCION: 200 EUR"],
    ]

    text = from_pdf(make_text_pdf(pages)).text

    for line in ("Expediente 456", "SANCION: 100 EUR", "SANCION: 200 EUR"):
        assert line in text


def test_scanned_pdf_is_not_supported() -> None:
    with pytest.raises(ScannedPdfNotSupported):
        from_pdf(make_image_pdf(2))


def test_scan_with_invisible_ocr_text_is_not_supported() -> None:
    data = make_ocr_scan_pdf(PAGE_2)

    with pytest.raises(ScannedPdfNotSupported):
        from_pdf(data)


def test_pdf_with_one_scanned_page_is_not_supported() -> None:
    with pytest.raises(ScannedPdfNotSupported):
        from_pdf(make_text_then_scan_pdf(PAGE_1, PAGE_2))


def test_small_logo_image_does_not_make_the_pdf_scanned() -> None:
    document = from_pdf(make_text_pdf_with_logo(PAGE_2))

    assert "Puede presentar alegaciones en el plazo de veinte dias." in document.text


# Fictional verification band, as printed vertically along the margin by electronic offices.
MARGIN_BAND = [
    "Codigo Validacion: ABCD1234EFGH5678 | Verificacion: https://sede.ejemplo.es/",
    "Documento firmado electronicamente desde la plataforma de ejemplo",
]


def test_rotated_margin_text_is_discarded() -> None:
    text = from_pdf(make_text_pdf_with_rotated_margin(PAGE_2, MARGIN_BAND)).text

    for fragment in ("ABCD1234EFGH5678", "Validacion", "noicadilaV", "firmado", "odamrif"):
        assert fragment not in text
    assert "Puede presentar alegaciones en el plazo de veinte dias." in text


def test_rotated_margin_does_not_change_horizontal_text() -> None:
    with_band = from_pdf(make_text_pdf_with_rotated_margin(PAGE_1, MARGIN_BAND)).text

    assert with_band == from_pdf(make_text_pdf([PAGE_1])).text


def test_pdf_larger_than_limit_is_rejected() -> None:
    data = make_text_pdf([PAGE_1])

    with pytest.raises(FileTooLarge) as excinfo:
        from_pdf(data, IngestLimits(max_bytes=len(data) - 1))

    assert excinfo.value.size == len(data)
    assert excinfo.value.max_bytes == len(data) - 1


def test_size_is_checked_before_parsing() -> None:
    with pytest.raises(FileTooLarge):
        from_pdf(b"not a pdf" * 10, IngestLimits(max_bytes=10))


def test_pdf_with_too_many_pages_is_rejected() -> None:
    data = make_text_pdf([PAGE_1, PAGE_2, PAGE_2])

    with pytest.raises(TooManyPages) as excinfo:
        from_pdf(data, IngestLimits(max_pages=2))

    assert (excinfo.value.pages, excinfo.value.max_pages) == (3, 2)


def test_pdf_at_exact_limits_is_accepted() -> None:
    data = make_text_pdf([PAGE_1, PAGE_2])

    document = from_pdf(data, IngestLimits(max_bytes=len(data), max_pages=2))

    assert document.page_count == 2


def test_invalid_pdf_raises_typed_error() -> None:
    with pytest.raises(InvalidPdf):
        from_pdf(b"this is not a pdf")


def test_errors_are_ingest_errors_without_letter_text() -> None:
    data = make_text_pdf([PAGE_1, PAGE_2, PAGE_2])
    errors: list[IngestError] = []
    for limits in (IngestLimits(max_bytes=1), IngestLimits(max_pages=1)):
        with pytest.raises(IngestError) as excinfo:
            from_pdf(data, limits)
        errors.append(excinfo.value)
    with pytest.raises(IngestError) as excinfo:
        from_pdf(make_image_pdf())
    errors.append(excinfo.value)

    for error in errors:
        assert "MUNICIPIO" not in str(error)
        assert "alegaciones" not in str(error)


# --- Pasted text --------------------------------------------------------------------------


def test_from_text_normalizes_pasted_text() -> None:
    document = from_text("  Plazo de  20 dias natu-\r\nrales.  ")

    assert document.source == SourceKind.TEXT
    assert document.page_count is None
    assert document.text == "Plazo de 20 dias naturales."


@pytest.mark.parametrize("text", ["", "  \r\n\t \n "])
def test_empty_text_is_rejected(text: str) -> None:
    with pytest.raises(EmptyText):
        from_text(text)


def test_text_length_limit_applies_to_the_normalized_text() -> None:
    limits = IngestLimits(max_text_chars=10)

    assert from_text("  veinte     dia\n\n\n", limits).text == "veinte dia"
    with pytest.raises(TextTooLong) as excinfo:
        from_text("alegaciones", limits)

    assert (excinfo.value.length, excinfo.value.max_chars) == (11, 10)
    assert "alegaciones" not in str(excinfo.value)


def test_text_length_limit_applies_to_pdfs() -> None:
    data = make_text_pdf([PAGE_1, PAGE_2])
    length = len(from_pdf(data).text)

    assert from_pdf(data, IngestLimits(max_text_chars=length)).page_count == 2
    with pytest.raises(TextTooLong) as excinfo:
        from_pdf(data, IngestLimits(max_text_chars=length - 1))
    assert "alegaciones" not in str(excinfo.value)


# --- Normalization ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Hyphen at end of line joins the word.
        ("bonifica-\ncion", "bonificacion"),
        ("bonifica-  \n  cion", "bonificacion"),
        ("bonifica-\r\ncion", "bonificacion"),
        ("bonifica-\nción", "bonificación"),
        ("in-\nter-\nmedio", "intermedio"),
        # Hyphen followed by uppercase or a digit on the next line is kept.
        ("Sant-\nCugat", "Sant-\nCugat"),
        ("2024-\n2025", "2024-\n2025"),
        # Ordinary hyphen inside a line is untouched.
        ("contencioso-administrativo", "contencioso-administrativo"),
        # A hyphen with no letter after it is not joined.
        ("total -\n100 EUR", "total -\n100 EUR"),
        # Multiple spaces, tabs and non-breaking spaces collapse to one space.
        ("100    EUR", "100 EUR"),
        ("100\t\tEUR", "100 EUR"),
        ("100\u00a0EUR", "100 EUR"),
        ("100 \u2003 EUR", "100 EUR"),
        # Leading and trailing spaces on every line are removed.
        ("  uno  \n  dos  ", "uno\ndos"),
        # Line breaks are unified; blank lines collapse to one.
        ("uno\r\ndos\rtres", "uno\ndos\ntres"),
        ("uno\n\n\n\ndos", "uno\n\ndos"),
        ("uno\n \n \t \ndos", "uno\n\ndos"),
        # Soft hyphens are removed.
        ("bonifi\u00adcacion", "bonificacion"),
        # Decomposed accents are composed (NFC).
        ("Resolucio\u0301n", "Resolución"),
        # Empty or blank input.
        ("", ""),
        (" \n\t\n ", ""),
    ],
)
def test_normalize_edge_cases(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


def test_normalize_preserves_case_and_accents() -> None:
    assert normalize("RESOLUCIÓN Sancionadora") == "RESOLUCIÓN Sancionadora"


@pytest.mark.parametrize(
    "raw",
    [
        "Podra abonarla con el 50% de bonifica-\n  cion\r\n\r\n\r\n en   el plazo.",
        "a-\n-\nb",
        "x - \n y\u00a0\u00ad-\nz",
        "\n\n  -\n\n  ",
    ],
)
def test_normalize_is_idempotent_and_deterministic(raw: str) -> None:
    once = normalize(raw)

    assert normalize(raw) == once
    assert normalize(once) == once


def test_malformed_pdf_that_breaks_the_parser_is_invalid() -> None:
    """The parser fails with a plain `IndexError`, not with one of its own exceptions."""
    data = make_text_pdf([PAGE_1]).replace(b"[0 0 595 842]", b"[0 0        ]")

    with pytest.raises(InvalidPdf):
        from_pdf(data)
