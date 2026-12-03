# Clasificación del documento (soportado / no soportado)
Labels: pipeline, ia
---
## Objetivo
Decidir si la carta es una sanción de tráfico y de qué tipo.

## Tareas
- Prompt `prompts/classify.md`.
- `classify.py`: `classify(doc, llm) -> Classification` con el modelo pequeño.
- Tipos: denuncia/incoación, resolución sancionadora, resolución estimatoria/archivo, requerimiento de identificación del conductor, otro.
- Si no es soportado: respuesta con emisor y tipo cuando se puedan identificar.

## Criterios de aceptación
- [ ] Tests con `FakeLLMClient` del flujo soportado y no soportado.
- [ ] Prueba manual con el caso 02 anonimizado: clasificado como resolución estimatoria/archivo (no como sanción).

## Depende de
#8
