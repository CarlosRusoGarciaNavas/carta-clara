# ADR 004 — Verificación de citas por código

- Estado: aceptado (2026-12-03). Sustituida parcialmente por ADR 006 (se elimina la coincidencia aproximada).

## Contexto
La propuesta de valor es "explicación verificable": ningún plazo, importe, obligación o recurso sin respaldo literal en la carta. Confiar en que el LLM cite bien no es una garantía.

## Decisión
- El LLM devuelve una `cita` por cada dato.
- El código busca la cita en el texto anonimizado normalizado: primero exacta; si falla, aproximada con `rapidfuzz` y un umbral muy alto (solo para tolerar espacios, saltos de línea y guiones). *Sustituido por ADR 006: solo coincidencia exacta tras normalizar.*
- Dato sin cita verificada → se descarta y se registra en la traza.
- Si cae la cita del veredicto → veredicto `revisar`.

## Consecuencias
- (+) "Citas verificadas = 100 %" pasa a ser una garantía del sistema, no una métrica esperanzadora.
- (+) Fallo seguro: ante la duda, se muestra menos y se pide revisar.
- (−) Una cita bien parafraseada por el modelo se descarta → se mide cuántos datos válidos se pierden (métrica de omisiones).
