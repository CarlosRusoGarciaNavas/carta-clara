# Orquestación del pipeline completo
Labels: pipeline
---
## Objetivo
Encadenar ingesta → anonimización → clasificación → extracción → verificación en una sola función.

## Tareas
- `pipeline.py`: `explain(input) -> Result` (soportado con explicación verificada, o no soportado, o error tipado).
- Traza por paso (tiempos, datos descartados, modelo usado) sin contenido de la carta, para las evals y los logs.
- Manejo de errores: PDF escaneado, demasiado grande, fuga detectada, fallo del LLM.

## Criterios de aceptación
- [ ] Test de extremo a extremo con `FakeLLMClient` para: carta soportada, no soportada, cita falsa (veredicto `revisar`) y PDF escaneado.
- [ ] La traza no contiene texto de la carta.

## Depende de
#4, #6, #7, #10
