"""Manual smoke test of the real LLM API with an invented, already anonymized letter.

COSTS MONEY: it makes one real call per tier. Not run by pytest.

Credentials: `ANTHROPIC_API_KEY` in `.env` (loaded here, without overriding the environment)
or in the environment, or an `ant auth login` profile.

    uv run python scripts/smoke_llm.py            # classification (small model)
    uv run python scripts/smoke_llm.py --extract  # also the intermediate model
"""

import argparse
import logging
import os
from pathlib import Path

from pydantic import BaseModel, Field

from carta_clara.llm import AnthropicClient, ModelTier
from carta_clara.schemas import Classification

# Invented letter: no real data, identifiers already replaced by markers.
LETTER = """AYUNTAMIENTO DE VILLAINVENTADA - POLICÍA LOCAL
NOTIFICACIÓN DE DENUNCIA
Interesado: [NOMBRE_1]
Domicilio: [DIRECCION_1]
Vehículo: [MATRICULA_1]
Hecho denunciado: estacionar en zona reservada para carga y descarga.
Importe de la multa: 90 euros. Con reducción del 50 % si se paga en el plazo de veinte días
naturales: 45 euros.
Puede presentar alegaciones en el plazo de veinte días naturales desde esta notificación.
"""

CLASSIFY_PROMPT = (
    "Eres un clasificador de cartas administrativas españolas. Indica si la carta es una "
    "sanción de tráfico soportada, su tipo, el organismo emisor y tu confianza (0 a 1)."
)

EXTRACT_PROMPT = (
    "Resume la carta en una frase sencilla y copia literalmente la frase de la carta que indica "
    "el importe."
)


class SmokeExtraction(BaseModel):
    """Tiny schema for the smoke test only."""

    summary: str = Field(description="Qué es la carta, en una frase.")
    amount_quote: str = Field(description="Frase literal de la carta con el importe.")


def _load_dotenv(path: Path) -> None:
    """Minimal `.env` loader (KEY=VALUE lines); existing variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--extract", action="store_true", help="also call the extraction model")
    args = parser.parse_args()

    _load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)

    client = AnthropicClient()

    print(f"\n== Clasificación ({client.model_for(ModelTier.CLASSIFY)}) ==")
    classification = client.structured(
        prompt=CLASSIFY_PROMPT, text=LETTER, schema=Classification, tier=ModelTier.CLASSIFY
    )
    print(classification.model_dump_json(indent=2))

    if args.extract:
        print(f"\n== Extracción ({client.model_for(ModelTier.EXTRACT)}) ==")
        extraction = client.structured(
            prompt=EXTRACT_PROMPT, text=LETTER, schema=SmokeExtraction, tier=ModelTier.EXTRACT
        )
        print(extraction.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
