"""The exact date of a deadline, read by code (ADR 009).

Only one `dd/mm/aaaa` date, right after an expression that makes it the limit; otherwise nothing.
"""

from datetime import date

import pytest

from carta_clara.web.deadlines import exact_deadline


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Fecha límite: 15/03/2027", date(2027, 3, 15)),
        ("FECHA LIMITE: 15/03/2027", date(2027, 3, 15)),
        ("Fecha límite de pago: 15/03/2027", date(2027, 3, 15)),
        ("Fecha de vencimiento: 15/03/2027", date(2027, 3, 15)),
        ("hasta el 15/03/2027", date(2027, 3, 15)),
        ("Hasta el día 15/03/2027", date(2027, 3, 15)),
        ("pagar antes del 29/02/2028 en la oficina", date(2028, 2, 29)),
        ("no más tarde del 15/03/2027", date(2027, 3, 15)),
        ("NO MAS TARDE DEL 15/03/2027", date(2027, 3, 15)),
        ("Vence el 15/03/2027", date(2027, 3, 15)),
    ],
)
def test_a_single_limit_date_is_read(text: str, expected: date) -> None:
    assert exact_deadline(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "20 días naturales desde el 01/03/2027",
        "veinte días hábiles a contar desde el 01/03/2027",
        "15/03/2027",
        "Notificada el 15/03/2027",
        "Fecha de notificación: 15/03/2027",
        "un mes desde el día siguiente al 15/03/2027",
    ],
)
def test_a_date_that_is_not_the_limit_gives_nothing(text: str) -> None:
    assert exact_deadline(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Fecha límite: 31/02/2027",  # no such day
        "Fecha límite: 29/02/2027",  # not a leap year
        "Fecha límite: 00/03/2027",
        "Fecha límite: 15/13/2027",
    ],
)
def test_an_impossible_date_gives_nothing(text: str) -> None:
    assert exact_deadline(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Desde el 01/03/2027 hasta el 15/03/2027",
        "Fecha límite: 15/03/2027 (o 5/4/2027 si se amplía)",
        "Fecha límite: 15/03/2027 o 15/03/2027",
    ],
)
def test_more_than_one_date_gives_nothing(text: str) -> None:
    assert exact_deadline(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "veinte días naturales",
        "VEINTE DIAS NATURALES",
        "Fecha límite: 15 de enero de 2026",
        "un mes",
        "",
        None,
    ],
)
def test_no_date_gives_nothing(text: str | None) -> None:
    assert exact_deadline(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Fecha límite: 5/3/2027",  # not dd/mm
        "Fecha límite: 15/03/27",  # not aaaa
        "Fecha límite: 15-03-2027",
        "Fecha límite: 115/03/2027",  # digits glued to the date
        "Fecha límite: 15/03/20271",
    ],
)
def test_a_looser_format_gives_nothing(text: str) -> None:
    assert exact_deadline(text) is None
