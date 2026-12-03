# Verificación de citas por código
Labels: pipeline
---
## Objetivo
Garantizar que ningún dato se muestra sin una cita que exista en la carta (ADR 004).

## Tareas
- `verify.py`: `verify(explanation, source_text) -> VerifiedExplanation`.
- Búsqueda exacta sobre texto normalizado; si falla, `rapidfuzz` con umbral alto (configurable) solo para tolerar espacios/saltos/guiones.
- Datos sin cita verificada se eliminan y se registran en una traza (`dropped_items`).
- Si se elimina la cita del veredicto → veredicto `revisar`.

## Criterios de aceptación
- [ ] Tests: cita exacta, cita con saltos de línea distintos, cita inventada (se descarta), cita parafraseada (se descarta).
- [ ] Test: veredicto `no` con cita falsa → pasa a `revisar`.
- [ ] Sin llamadas al LLM.

## Depende de
#3
