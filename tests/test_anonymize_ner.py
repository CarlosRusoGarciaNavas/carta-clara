"""Tests for names and addresses (NER layer) and the combined `anonymize` (step 2).

Every name and address below is invented: no real person's data.
"""

from pathlib import Path

import pytest
import spacy

from carta_clara.anonymize import anonymize, assert_clean
from carta_clara.ner import build_analyzer, is_public_entity
from carta_clara.schemas import Document, SourceKind


@pytest.fixture(scope="module", autouse=True)
def _analyzer() -> None:
    """Load the spaCy model once for the whole module."""
    build_analyzer()


def test_analyzer_is_spanish_only() -> None:
    analyzer = build_analyzer()

    assert analyzer.supported_languages == ["es"]
    assert set(analyzer.nlp_engine.get_supported_languages()) == {"es"}
    # Presidio's default setup downloads `en_core_web_lg`; ours must never load or fetch it.
    assert not spacy.util.is_package("en_core_web_lg")
    assert {r.supported_language for r in analyzer.registry.recognizers} == {"es"}


def _anonymize(text: str) -> str:
    return anonymize(Document(text=text, source=SourceKind.TEXT)).text


# (text, personal value that must disappear, marker that must take its place)
NAMES: list[tuple[str, str, str]] = [
    # Recipient block at the top of the letter.
    ("D. Tomás Ferrandis Albiol\nC/ Inventada 12, 3º B\n46001 Valencia", "Ferrandis", "NOMBRE"),
    # Labeled field, upper case and "SURNAMES, NAME" order.
    ("Nombre: GARCÍA LÓPEZ, MARÍA\nNIF: 12345678Z", "GARCÍA LÓPEZ, MARÍA", "NOMBRE"),
    ("TITULAR: JUAN PÉREZ MARTÍN", "JUAN PÉREZ MARTÍN", "NOMBRE"),
    ("Recurrente: OLIVIA MANRESA DUARTE\nNIF: 12345678Z", "OLIVIA MANRESA DUARTE", "NOMBRE"),
    ("Deudora: CONSTANZA VILLARROEL ESPARTERO", "CONSTANZA VILLARROEL ESPARTERO", "NOMBRE"),
    # In the middle of a sentence of the body.
    (
        "Vistas las alegaciones presentadas por Juan Pérez Martín en fecha 3 de marzo, "
        "se acuerda el archivo.",
        "Juan Pérez Martín",
        "NOMBRE",
    ),
    ("Dña. Lucía Fernández de la Vega presentó alegaciones.", "Lucía Fernández", "NOMBRE"),
    # Signature at the end.
    ("En Cheste, a 10 de septiembre de 2026.\nFdo.: Ana Ruiz Soler", "Ana Ruiz Soler", "NOMBRE"),
]

ADDRESSES: list[tuple[str, str, str]] = [
    ("Domicilio: C/ Inventada 12, 3º B, 46001 Valencia", "Inventada 12", "DIRECCION"),
    (
        "notificado al interesado con domicilio en Avda. de la Ficción, nº 45, de esta localidad.",
        "Ficción",
        "DIRECCION",
    ),
    ("con domicilio en la Plaza Mayor s/n de Villaficticia", "Plaza Mayor s/n", "DIRECCION"),
    ("DOMICILIO: CALLE LOS ALMENDROS INVENTADOS 8 | Municipio", "ALMENDROS", "DIRECCION"),
]


@pytest.mark.parametrize(("text", "value", "category"), NAMES + ADDRESSES)
def test_redacts_names_and_addresses_anywhere(text: str, value: str, category: str) -> None:
    result = _anonymize(text)

    assert value not in result
    assert f"[{category}_1]" in result
    assert_clean(result)


# Issuing bodies, offices and legal references must come out unchanged.
PUBLIC_TEXTS = [
    "AYUNTAMIENTO DE CHESTE",
    "Ayuntamiento de Cheste",
    "El Alcalde resolverá el procedimiento.",
    "Resolución de Alcaldía 2025-4777",
    "Fdo.: El Alcalde",
    "Sr. Alcalde-Presidente",
    "Policía Local de Cheste",
    "el Inspector de Policía Local",
    "Jefatura Provincial de Tráfico de Valencia",
    "Dirección General de Tráfico",
    "Juzgado de lo Contencioso-Administrativo de Valencia",
    "Registro General del Ayuntamiento",
    "Real Decreto Legislativo 6/2015, de 30 de octubre",
    "Ley 39/2015 de Procedimiento Administrativo Común",
    "Lugar de la infracción: CARRETERA DE LIRIA S/N",
]


@pytest.mark.parametrize("text", PUBLIC_TEXTS)
def test_keeps_issuer_and_public_entities(text: str) -> None:
    result = anonymize(Document(text=text, source=SourceKind.TEXT))

    assert result.text == text
    assert result.entity_counts == {}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A name must not swallow the label of the next line.
        (
            "Nombre: Ana Gil\nPlazo para pagar: 20 días naturales",
            "Nombre: [NOMBRE_1]\nPlazo para pagar: 20 días naturales",
        ),
        (
            "Interesado: Juan Pérez Martín\nImporte de la multa: 200 euros",
            "Interesado: [NOMBRE_1]\nImporte de la multa: 200 euros",
        ),
        (
            "D. Tomás Ferrandis Albiol\nPlazo de alegaciones: 20 días",
            "D. [NOMBRE_1]\nPlazo de alegaciones: 20 días",
        ),
        # A surname that is also a public word is still a name after a person cue.
        ("D. Pedro Junta Ramos", "D. [NOMBRE_1]"),
        ("Interesado: Pedro Registro Sanz", "Interesado: [NOMBRE_1]"),
        ("Sr. Ley Gómez presentó alegaciones.", "Sr. [NOMBRE_1] presentó alegaciones."),
        ("Titular: Juan Consta Ruiz", "Titular: [NOMBRE_1]"),
        # Street type in lower case.
        ("con domicilio en calle de las Flores 3, 2º A", "con domicilio en [DIRECCION_1]"),
    ],
)
def test_exact_redaction(text: str, expected: str) -> None:
    assert _anonymize(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        # "DENUNCIADO:" inside "HECHO DENUNCIADO:" is not a name label (case 02).
        "NORMATIVA INFRINGIDA: ART. 50; HECHO DENUNCIADO: CIRCULAR A\n41 KM/H",
        # A status after a person label is not a name.
        "Conductor: NO IDENTIFICADO",
        "Denunciado: CONDUCTOR DESCONOCIDO",
        "la partida presupuestaria 2026",
    ],
)
def test_keeps_text_that_is_not_a_name_or_address(text: str) -> None:
    assert _anonymize(text) == text


@pytest.mark.parametrize("case", ["caso-01", "caso-02"])
def test_corpus_letters_keep_their_content(case: str) -> None:
    """The corpus is already anonymized: the NER layer must not erase content from it."""
    text = (Path(__file__).parents[1] / "evals" / "corpus" / f"{case}.txt").read_text(
        encoding="utf-8"
    )

    result = anonymize(Document(text=text, source=SourceKind.TEXT))

    # No new names; the only new detection allowed is the issuer's address (documented).
    assert "NOMBRE" not in result.entity_counts
    for line in text.splitlines():
        if "[" not in line and "Cajal" not in line:
            assert line in result.text, line


@pytest.mark.parametrize(
    "value",
    ["Ayuntamiento de Cheste", "El Alcalde", "Policía Local", "Jefatura Provincial de Tráfico"],
)
def test_public_entity_exceptions(value: str) -> None:
    assert is_public_entity(value)


def test_person_is_not_a_public_entity() -> None:
    assert not is_public_entity("Juan Pérez Martín")


def test_same_name_gets_same_marker_and_is_propagated() -> None:
    text = (
        "Interesado: Juan Pérez Martín\n"
        "Las alegaciones de JUAN PÉREZ MARTÍN se estiman. Notifíquese a Juan Pérez Martín."
    )

    result = anonymize(Document(text=text, source=SourceKind.TEXT))

    assert "Pérez" not in result.text
    assert "PÉREZ" not in result.text
    assert result.text.count("[NOMBRE_1]") == 3
    assert result.entity_counts == {"NOMBRE": 1}


def test_combines_rules_and_ner() -> None:
    result = anonymize(
        Document(text="Titular: María Soler Bru, con DNI 12345678Z.", source=SourceKind.TEXT)
    )

    assert result.text == "Titular: [NOMBRE_1], con DNI [DNI_1]."
    assert result.entity_counts == {"DNI": 1, "NOMBRE": 1}


def test_does_not_touch_rule_markers() -> None:
    text = "Titular: DNI [DNI_1]. Domicilio: [DIRECCION_1] [CP_1] - VALENCIA"

    result = anonymize(Document(text=text, source=SourceKind.TEXT))

    assert result.text == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Domicilio: [DIRECCION_1]\nOficina: con domicilio en calle de las Flores 3, 2º A",
            "Domicilio: [DIRECCION_1]\nOficina: con domicilio en [DIRECCION_2]",
        ),
        (
            "Titular: [NOMBRE_1]\nInteresado: Juan Pérez Martín",
            "Titular: [NOMBRE_1]\nInteresado: [NOMBRE_2]",
        ),
    ],
)
def test_new_marker_is_numbered_after_existing_ones(text: str, expected: str) -> None:
    assert _anonymize(text) == expected


# Invented letter modeled on cases 01 and 02. All personal data is fictional.
LETTER = """AYUNTAMIENTO DE CHESTE
Policía Local
Plaza Doctor Cajal 1 - 46380 Cheste (Valencia)
Teléfono de atención: 962 51 00 00 · registro@cheste.es

D. Tomás Ferrandis Albiol
C/ Inventada 12, 3º B
46001 Valencia

NOTIFICACIÓN DE DENUNCIA
Expediente nº 2026/004512
Nombre: FERRANDIS ALBIOL, TOMÁS
NIF: 12345678Z
Domicilio: C/ Inventada 12, 3º B, 46001 Valencia
Vehículo: matrícula 1234 BCD
Lugar de la infracción: CARRETERA DE LIRIA S/N

Se ha formulado contra el vehículo de su titularidad la presente denuncia. La persona
instructora es el Inspector de Policía Local; resuelve el Alcalde.

Podrá ABONARLA con el 50% de bonificación en el plazo de 20 DIAS NATURALES.
Si usted no era el conductor, deberá identificar a la persona conductora. Consta como
conductor habitual Marta Llopis Gimeno, con domicilio en Avda. de la Ficción, nº 45.

Cheste, 12 de enero de 2026
EL ALCALDE
Fdo.: Vicente Navarro Soria
"""

LETTER_PERSONAL = [
    "Tomás",
    "TOMÁS",
    "Ferrandis",
    "FERRANDIS",
    "Inventada 12",
    "Marta Llopis",
    "Ficción",
    "Vicente Navarro",
    "12345678Z",
    "1234 BCD",
    "46001",
]

LETTER_KEPT = [
    "AYUNTAMIENTO DE CHESTE",
    "Policía Local",
    "Inspector de Policía Local",
    "resuelve el Alcalde",
    "EL ALCALDE",
    "962 51 00 00",
    "registro@cheste.es",
    "20 DIAS NATURALES",
    "CARRETERA DE LIRIA S/N",
]


def test_letter_has_no_names_or_addresses_left() -> None:
    result = anonymize(Document(text=LETTER, source=SourceKind.TEXT))

    for value in LETTER_PERSONAL:
        assert value not in result.text, value
    for value in LETTER_KEPT:
        assert value in result.text, value
    assert_clean(result.text)
    assert result.entity_counts["NOMBRE"] >= 3
    assert result.entity_counts["DIRECCION"] >= 2
