# Configurar el proyecto Python, tooling y CI
Labels: setup
---
## Objetivo
Dejar el repo listo para desarrollar: proyecto Python con `uv`, estructura de carpetas de la arquitectura, linter, tests y CI.

## Tareas
- `pyproject.toml` con Python 3.12, gestionado con `uv`.
- Estructura `src/carta_clara/` (módulos vacíos de `docs/02-arquitectura.md`), `tests/`, `evals/{corpus,gold,results}/`.
- `ruff` (lint + formato) y `pytest` configurados; `pre-commit` con ruff.
- `.env.example` con `ANTHROPIC_API_KEY=`.
- GitHub Action `ci.yml`: en cada push/PR → `uv sync`, `ruff check`, `ruff format --check`, `pytest`.
- Actualizar la sección "Stack y comandos" de `CLAUDE.md` con los comandos reales.

## Criterios de aceptación
- [ ] `uv sync && uv run pytest` funciona en limpio (con un test trivial).
- [ ] `uv run ruff check .` pasa.
- [ ] La CI se ejecuta y pasa en la PR.
- [ ] `CLAUDE.md` refleja los comandos reales.

## Depende de
—
