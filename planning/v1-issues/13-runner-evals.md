# Runner de evaluaciones y métricas
Labels: evals
---
## Objetivo
Ejecutar el pipeline sobre el corpus y calcular las métricas del PRD.

## Tareas
- `evals/run_evals.py`: ejecuta `explain` sobre cada carta y compara con su gold.
- Métricas: veredicto correcto, clasificación, plazos/obligaciones inventados y omitidos, citas verificadas, datos descartados, fugas de PII (comprobando lo enviado al LLM), coste y latencia.
- Resultados reales y sintéticos por separado.
- Salida: `evals/results/<fecha>.json` + resumen en Markdown listo para el README.
- Opción `--model` para comparar modelos.

## Criterios de aceptación
- [ ] Funciona con `FakeLLMClient` (test) y con la API real sobre los casos 01–02.
- [ ] El resumen marca en rojo los fallos críticos (veredicto `no` incorrecto, plazos inventados, fugas).

## Depende de
#11, #12
