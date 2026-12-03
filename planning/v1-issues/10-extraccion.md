# Extracción estructurada de la explicación
Labels: pipeline, ia
---
## Objetivo
Generar la `Explanation` con veredicto, opciones, plazos, importe, dónde, recursos y "no indicado", con una cita por dato.

## Tareas
- Prompt `prompts/extract.md` con las reglas: plazos tal cual; opciones excluyentes como elección; recursos contra resoluciones favorables marcados como opcionales; datos ausentes en `no_indicado`; ante la duda, `revisar`.
- `extract.py`: `extract(doc, classification, llm) -> Explanation` con el modelo intermedio.
- Ejemplos (few-shot) solo con cartas sintéticas o anonimizadas.

## Criterios de aceptación
- [ ] Tests con `FakeLLMClient`.
- [ ] Prueba manual con los casos 01 y 02 anonimizados: cumplen las respuestas esperadas de `docs/corpus/casos-01-02.md`.

## Depende de
#9
