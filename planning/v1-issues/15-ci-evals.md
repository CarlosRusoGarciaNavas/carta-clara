# Evals en GitHub Actions bajo demanda
Labels: evals, setup
---
## Objetivo
Poder lanzar las evals desde GitHub sin ejecutarlas en cada push (coste).

## Tareas
- Workflow `evals.yml` con `workflow_dispatch` (parámetro opcional de modelo).
- Secreto `ANTHROPIC_API_KEY` en el repo.
- Publicar el resumen como artefacto y en el resumen del job.

## Criterios de aceptación
- [ ] El workflow se ejecuta manualmente y muestra el resumen de métricas.

## Depende de
#13
