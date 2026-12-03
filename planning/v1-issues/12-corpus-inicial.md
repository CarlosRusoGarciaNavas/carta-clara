# Corpus inicial: casos 01 y 02 anonimizados y formato gold
Labels: evals
---
## Objetivo
Definir el formato de las anotaciones y meter los dos casos críticos en el corpus.

## Tareas
- Formato `evals/gold/<id>.yaml`: `id`, `source` (real / público / TEU / sintético), `synthetic`, `supported`, `document_type`, `verdict`, `options` (con plazo y fragmento clave), `amount`, `appeals` (con `optional`), `must_not` (errores prohibidos), `pii` (identificadores que no pueden llegar al LLM).
- Casos 01 y 02 anonimizados a mano en `evals/corpus/` (texto) a partir de los originales de `private/`.
- Gold de ambos a partir de `docs/corpus/casos-01-02.md`.
- Documentar el formato en `evals/README.md`.

## Criterios de aceptación
- [ ] Ningún dato personal real en el repo (revisión manual + `assert_clean` sobre los textos).
- [ ] Los dos gold validan contra el esquema del formato.

## Depende de
#3
