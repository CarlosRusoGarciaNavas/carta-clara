# Docker y despliegue público
Labels: deploy
---
## Objetivo
Ejecutable con un comando y accesible públicamente (ADR 005).

## Tareas
- `Dockerfile` multi-stage con el modelo de spaCy incluido; imagen lo más ligera posible.
- `docker run -e ANTHROPIC_API_KEY=… -p 8000:8000 carta-clara` funciona.
- Comparar 2–3 PaaS (memoria, precio, arranque en frío) y elegir; actualizar ADR 005 con la decisión.
- Despliegue automático desde `main`.

## Criterios de aceptación
- [ ] La app funciona en local con Docker.
- [ ] URL pública operativa con los casos 01 y 02.
- [ ] ADR 005 actualizado.

## Depende de
#17
