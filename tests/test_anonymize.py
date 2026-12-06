"""Tests for rule-based anonymization and the safety check (step 2).

Every identifier below is invented: no real person's data.
"""

import pytest

from carta_clara.anonymize import (
    PiiLeakDetected,
    assert_clean,
    find_identifiers,
    redact_identifiers,
)

# (category, text containing exactly one identifier of that category, the identifier)
POSITIVES: list[tuple[str, str, str]] = [
    ("DNI", "Titular con DNI 12345678Z, domiciliado", "12345678Z"),
    ("DNI", "D.N.I.: 12.345.678-Z", "12.345.678-Z"),
    ("DNI", "NIF 87654321 x del denunciado", "87654321 x"),
    ("DNI", "DNI 12 345 678 Z del titular", "12 345 678 Z"),
    ("DNI", "DNI 1234567-Z (antiguo)", "1234567-Z"),
    ("DNI", "DNI: 12345678 del titular", "12345678"),
    # Masked DNI/NIE, as printed in official notifications.
    ("DNI", "Interesado: [NOMBRE_1], DNI ***5137**", "***5137**"),
    ("DNI", "con NIF ****7413*K notificado", "****7413*K"),
    ("DNI", "titular *****531 en el expediente", "*****531"),
    ("DNI", "NIE X***6402*R", "X***6402*R"),
    ("NIE", "NIE X1234567L del titular", "X1234567L"),
    ("NIE", "con NIE Y-7654321-H.", "Y-7654321-H"),
    ("NIE", "documento z1234567r", "z1234567r"),
    ("NIE", "NIE X.1234567.L", "X.1234567.L"),
    ("MATRICULA", "Vehículo matrícula 1234 BCD marca", "1234 BCD"),
    ("MATRICULA", "matrícula 5678-KLM.", "5678-KLM"),
    ("MATRICULA", "matrícula 9012fgh", "9012fgh"),
    ("MATRICULA", "matrícula antigua V-1234-AB", "V-1234-AB"),
    ("MATRICULA", "matrícula M 5678 XZ", "M 5678 XZ"),
    ("MATRICULA", "ciclomotor C1234BCD", "C1234BCD"),
    ("MATRICULA", "remolque R1234BCD", "R1234BCD"),
    ("IBAN", "Cuenta ES91 2100 0418 4502 0005 1332 para el pago", "ES91 2100 0418 4502 0005 1332"),
    ("IBAN", "IBAN: ES9121000418450200051332.", "ES9121000418450200051332"),
    ("IBAN", "IBAN extranjero DE89370400440532013000", "DE89370400440532013000"),
    ("IBAN", "IBAN ES91 2100 0418 45 0200051332.", "ES91 2100 0418 45 0200051332"),
    ("IBAN", "IBAN ES 91 2100 0418 4502 0005 1332", "ES 91 2100 0418 4502 0005 1332"),
    ("IBAN", "cuenta 2100 0418 45 0200051332 del banco", "2100 0418 45 0200051332"),
    ("EMAIL", "contacto: juan.perez@gmail.com.", "juan.perez@gmail.com"),
    ("EMAIL", "correo sedeno.juan@empresa-ficticia.com", "sedeno.juan@empresa-ficticia.com"),
    ("EMAIL", "correo contacto@ono.com", "contacto@ono.com"),
    ("EMAIL", "correo maria_lopez85@empresa-ficticia.com", "maria_lopez85@empresa-ficticia.com"),
    ("EMAIL", "email info.personal@hotmail.es", "info.personal@hotmail.es"),
    ("TELEFONO", "Tel. 612 345 678 del interesado", "612 345 678"),
    ("TELEFONO", "móvil +34 612345678", "+34 612345678"),
    ("TELEFONO", "teléfono 961 23 45 67", "961 23 45 67"),
    ("TELEFONO", "llamar al 0034 712-345-678", "0034 712-345-678"),
    ("CP", "C/ Inventada 1, 46380 Cheste", "46380"),
    ("CP", "CP 08001 Barcelona", "08001"),
    ("CP", "código postal: 52006", "52006"),
    ("CP", "C.P.46380 Cheste", "46380"),
    ("REFERENCIA", "Identificación: 0118260423 | Importe: 50,00 €", "0118260423"),
    ("REFERENCIA", "IDENTIFICACION : 011 826 0423", "011 826 0423"),
    ("REFERENCIA", "Clave de liquidación: K1610126009918834", "K1610126009918834"),
    ("EXPEDIENTE", "Expediente nº 2026/001234 de tráfico", "2026/001234"),
    ("EXPEDIENTE", "Nº Expte.: SAN-2026-0457", "SAN-2026-0457"),
    ("EXPEDIENTE", "expediente sancionador número 7781/26.", "7781/26"),
    ("EXPEDIENTE", "Ref. 2026ABC99", "2026ABC99"),
    ("EXPEDIENTE", "Exp.: 2026/1234", "2026/1234"),
    ("EXPEDIENTE", "Nº Denuncia: 2026-000123", "2026-000123"),
    ("EXPEDIENTE", "Boletín nº ABC123456", "ABC123456"),
    ("CSV", "Código Seguro de Verificación (CSV): 1A2B3C4D5E6F7G", "1A2B3C4D5E6F7G"),
    ("CSV", "CSV: H7K2-99XP-QQ31", "H7K2-99XP-QQ31"),
    ("CSV", "código de validación 4F7Z9Q2W", "4F7Z9Q2W"),
    ("CSV", "https://sede.ejemplo/validar?csv=ABC1234XYZ", "ABC1234XYZ"),
    ("CSV", "CSV 1A2B 3C4D 5E6F en la sede", "1A2B 3C4D 5E6F"),
    ("USUARIO", "Usuario: TIT4567 para acceder", "TIT4567"),
    ("USUARIO", "login=ana2026", "ana2026"),
    ("USUARIO", "USUARIO:Q8W9E0", "Q8W9E0"),
    ("USUARIO", "Usuario CH26X4512 en el portal", "CH26X4512"),
    ("CONTRASENA", "Contraseña: xY7#kL9! en la sede", "xY7#kL9!"),
    ("CONTRASENA", "clave de acceso: 4521", "4521"),
    ("CONTRASENA", "PIN: 0099", "0099"),
    ("CONTRASENA", "PIN 1234 de acceso", "1234"),
    ("CONTRASENA", "Código de acceso: 7788AB", "7788AB"),
]

# Text that must come out unchanged: useful data, legal references, amounts, dates.
NEGATIVES: list[tuple[str, str]] = [
    ("REFERENCIA", "Identificación del conductor: 20 días naturales"),
    ("REFERENCIA", "Identificación: 20 días naturales desde la notificación"),
    ("REFERENCIA", "la clave de liquidación figura en el reverso"),
    ("DNI", "SANCIÓN: 100 €. PUNTOS: 0."),
    ("DNI", "Resolución de fecha 10/09/2026."),
    ("DNI", "Importe 12345678 euros"),
    ("DNI", "**IMPORTANTE**: lea la carta"),
    ("DNI", "velocidad 41*30 km/h"),
    ("DNI", "campo ****** sin datos"),
    ("NIE", "Real Decreto Legislativo 6/2015, de 30 de octubre"),
    ("NIE", "zona X1234 del parking"),
    ("MATRICULA", "en el año 2026 de forma"),
    ("MATRICULA", "Real Decreto 1428/2003 RGC"),
    ("MATRICULA", "en 2026 las alegaciones"),
    ("IBAN", "ES un plazo de 20 DIAS NATURALES"),
    ("IBAN", "artículo ES12 del reglamento"),
    ("EMAIL", "registro@cheste.es"),
    ("EMAIL", "atencion.ciudadano@ayuntamiento-ficticio.es"),
    ("EMAIL", "consultas@dgt.es"),
    ("EMAIL", "multas@sede.gob.es"),
    ("TELEFONO", "Teléfono de atención al ciudadano: 962 51 00 00"),
    ("TELEFONO", "Información en el 900 123 456"),
    ("TELEFONO", "Atención al ciudadano en el 96 251 00 01, de 9 a 14 h"),
    ("TELEFONO", "Llame al 060"),
    ("TELEFONO", "Importe: 612.345,67 €"),
    ("CP", "SANCIÓN: 100000 €"),
    ("CP", "Ley 18/2009, de 23 de noviembre"),
    ("CP", "Importe 12.345 €"),
    ("CP", "60000 vehículos"),
    ("CP", "un total de 30000 euros"),
    ("EXPEDIENTE", "NO se prosiga con el expediente sancionador, procediendo al archivo"),
    ("EXPEDIENTE", "según la referencia normativa"),
    ("EXPEDIENTE", "HECHO DENUNCIADO: 41 km/h. La denuncia 30 días después."),
    ("EXPEDIENTE", "NOTIFICACIÓN DE DENUNCIA\nHECHO: circular a 41 km/h"),
    ("CSV", "Puede comprobar el CSV en la sede electrónica"),
    ("USUARIO", "el usuario de la vía pública"),
    ("CONTRASENA", "la contraseña que figura en la carta"),
]


@pytest.mark.parametrize(("category", "text", "value"), POSITIVES)
def test_redacts_identifier(category: str, text: str, value: str) -> None:
    result = redact_identifiers(text)

    assert value not in result.text
    assert f"[{category}_1]" in result.text
    assert result.entity_counts == {category: 1}
    assert_clean(result.text)


# First positive example of each category.
FIRST_POSITIVES = list(
    {category: (category, text, value) for category, text, value in reversed(POSITIVES)}.values()
)


@pytest.mark.parametrize(("category", "text", "value"), FIRST_POSITIVES)
def test_new_marker_is_numbered_after_existing_ones(category: str, text: str, value: str) -> None:
    previous = f"Anterior: [{category}_1]\n"

    result = redact_identifiers(previous + text)

    assert value not in result.text
    assert result.text.startswith(previous)
    assert result.text.count(f"[{category}_1]") == 1
    assert f"[{category}_2]" in result.text
    assert result.entity_counts == {category: 1}
    assert_clean(result.text)


def test_numbering_starts_after_the_highest_marker_of_the_same_category() -> None:
    result = redact_identifiers("[DNI_3], [DNI_1] y [NIE_5]. DNI 12345678Z y DNI 87654321X.")

    assert result.text == "[DNI_3], [DNI_1] y [NIE_5]. DNI [DNI_4] y DNI [DNI_5]."
    assert result.entity_counts == {"DNI": 2}


@pytest.mark.parametrize(("category", "text"), NEGATIVES)
def test_keeps_text_that_is_not_an_identifier(category: str, text: str) -> None:
    result = redact_identifiers(text)

    assert result.text == text, category
    assert result.entity_counts == {}
    assert_clean(text)


def test_every_category_has_positive_and_negative_examples() -> None:
    positive = {category for category, _, _ in POSITIVES}
    negative = {category for category, _ in NEGATIVES}
    assert positive == negative
    assert len(positive) == 12


@pytest.mark.parametrize(
    "text",
    [
        "El interesado comunicó al Ayuntamiento su teléfono 654 32 10 98.",
        "Policía Local: 96 251 00 01",
        "AYUNTAMIENTO DE CHESTE - titular localizable en el 712 345 678",
        # The service phrase is in another sentence: it does not protect this phone.
        "Teléfono de atención en la sede. El titular facilitó el 654 32 10 98.",
    ],
)
def test_mentioning_the_issuer_does_not_keep_a_phone(text: str) -> None:
    result = redact_identifiers(text)

    assert result.entity_counts == {"TELEFONO": 1}
    assert "[TELEFONO_1]" in result.text


def test_credential_keeps_closing_punctuation_and_sentence_boundary() -> None:
    # If the credential swallowed the ".", the phone would join the "información" sentence
    # and be kept.
    text = "Para más información, usuario: abc123. Su móvil es 612345678."

    result = redact_identifiers(text)

    assert result.text == "Para más información, usuario: [USUARIO_1]. Su móvil es [TELEFONO_1]."
    assert_clean(result.text)


def test_separator_dot_bounds_the_sentence() -> None:
    result = redact_identifiers("informacion@cheste.es · titular 612345678")

    assert result.text == "informacion@cheste.es · titular [TELEFONO_1]"


def test_detected_value_is_propagated_to_unlabeled_occurrences() -> None:
    text = "Nº DE EXPEDIENTE: 52731964\nAsunto: Notificación denuncia-52731964."

    result = redact_identifiers(text)

    assert (
        result.text
        == "Nº DE EXPEDIENTE: [EXPEDIENTE_1]\nAsunto: Notificación denuncia-[EXPEDIENTE_1]."
    )
    assert result.entity_counts == {"EXPEDIENTE": 1}
    assert "52731964" not in result.text
    assert_clean(result.text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "CSV: 7HQK2M9PZ4XW. Verifique 7HQK2M9PZ4XW en la sede.",
            "CSV: [CSV_1]. Verifique [CSV_1] en la sede.",
        ),
        (
            "DNI: 23456789. Titular 23.456.789, notificado.",
            "DNI: [DNI_1]. Titular [DNI_1], notificado.",
        ),
        (
            "DNI ***5137**. Ref. interna ***5137**/26",
            "DNI [DNI_1]. Ref. interna [DNI_1]/26",
        ),
        (
            "Usuario: ANAGARCIA. Acceda como anagarcia al portal.",
            "Usuario: [USUARIO_1]. Acceda como [USUARIO_1] al portal.",
        ),
    ],
)
def test_propagation_matches_format_variants(text: str, expected: str) -> None:
    result = redact_identifiers(text)

    assert result.text == expected
    assert_clean(result.text)


def test_short_values_are_not_propagated() -> None:
    result = redact_identifiers("PIN: 12. Plazo de 12 días.")

    assert result.text == "PIN: [CONTRASENA_1]. Plazo de 12 días."


def test_propagation_does_not_touch_markers() -> None:
    result = redact_identifiers("Expediente nº DNI_1 y DNI 12345678Z. Expediente: 1234X.")

    assert "[DNI_1]" in result.text
    assert result.text.count("[") == result.text.count("]")
    assert_clean(result.text)


def test_same_value_gets_same_marker() -> None:
    text = "DNI 12345678Z. Repetido: 12.345.678-Z. Otro: 87654321X. Matrícula 1234 BCD y 1234-BCD."

    result = redact_identifiers(text)

    assert result.text == (
        "DNI [DNI_1]. Repetido: [DNI_1]. Otro: [DNI_2]. Matrícula [MATRICULA_1] y [MATRICULA_1]."
    )
    assert result.entity_counts == {"DNI": 2, "MATRICULA": 1}


def test_redaction_is_idempotent() -> None:
    once = redact_identifiers("Usuario: [USUARIO_1] con DNI [DNI_1] y CSV: [CSV_1]")

    assert once.text == "Usuario: [USUARIO_1] con DNI [DNI_1] y CSV: [CSV_1]"
    assert once.entity_counts == {}


# Invented letter modeled on case 01 (complaint notice). All personal data is fictional.
LETTER = """AYUNTAMIENTO DE CHESTE
Plaza Doctor Cajal 1 - 46380 Cheste (Valencia)
Teléfono de atención: 962 51 00 00 · registro@cheste.es

NOTIFICACIÓN DE DENUNCIA
Expediente nº 2026/004512
Titular: DNI 12345678Z
Domicilio: C/ Inventada 7, 3º B, 46001 Valencia
Contacto del titular: 654 32 10 98 · titular.ficticio@gmail.com
Vehículo: matrícula 1234 BCD (antigua V-9876-ZX)

HECHO DENUNCIADO: circular a 41 km/h con limitación de 30 km/h. GRAVE.
SANCIÓN: 100 €. PUNTOS: 0. Art. 50 RGC, Real Decreto 1428/2003.

Podrá ABONARLA con el 50% de bonificación en el plazo de 20 DIAS NATURALES
mediante transferencia a la cuenta ES91 2100 0418 4502 0005 1332.

Si usted no era el conductor del vehículo, deberá en un plazo de 20 DIAS NATURALES
identificar a la persona conductora en el portal de identificación:
Usuario: CH26X4512  Contraseña: Pq7!rT2z

Conductor identificado anteriormente: NIE X1234567L, tel. +34 712 345 678.
Código Seguro de Verificación (CSV): 7HQK2M9PZ4XW
"""

LETTER_IDENTIFIERS = [
    "2026/004512",
    "12345678Z",
    "46001",
    "654 32 10 98",
    "titular.ficticio@gmail.com",
    "1234 BCD",
    "V-9876-ZX",
    "ES91 2100 0418 4502 0005 1332",
    "CH26X4512",
    "Pq7!rT2z",
    "X1234567L",
    "712 345 678",
    "7HQK2M9PZ4XW",
]


def test_letter_has_no_identifiers_left() -> None:
    result = redact_identifiers(LETTER)

    for value in LETTER_IDENTIFIERS:
        assert value not in result.text, value
    assert find_identifiers(result.text) == {}
    assert_clean(result.text)

    # Useful content of the issuing body and the letter survives.
    for kept in [
        "962 51 00 00",
        "registro@cheste.es",
        "20 DIAS NATURALES",
        "SANCIÓN: 100 €",
        "Real Decreto 1428/2003",
        "Art. 50 RGC",
    ]:
        assert kept in result.text, kept

    assert result.entity_counts == {
        "IBAN": 1,
        "EMAIL": 1,
        "USUARIO": 1,
        "CONTRASENA": 1,
        "CSV": 1,
        "EXPEDIENTE": 1,
        "DNI": 1,
        "NIE": 1,
        "MATRICULA": 2,
        "TELEFONO": 2,
        "CP": 2,
    }


def test_assert_clean_fails_with_a_dni() -> None:
    with pytest.raises(PiiLeakDetected) as excinfo:
        assert_clean("El titular, con DNI 12345678Z, presentó alegaciones.")

    assert excinfo.value.counts == {"DNI": 1}
    # The message may end up in logs: it must not contain the identifier.
    assert "12345678Z" not in str(excinfo.value)
    assert "DNI" in str(excinfo.value)


def test_assert_clean_passes_on_clean_text() -> None:
    assert_clean("Podrá ABONARLA con el 50% de bonificación. Expediente [EXPEDIENTE_1].")
