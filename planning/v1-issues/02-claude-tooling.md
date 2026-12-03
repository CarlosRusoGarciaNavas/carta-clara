# Configurar Claude Code para el proyecto: comandos, subagente revisor y hooks
Labels: setup
---
## Objetivo
Que el flujo de desarrollo con IA del método quede versionado en `.claude/`.

## Tareas
- Comando `/issue <n>`: lee la issue con `gh`, crea la rama `issue-<n>-<slug>` y entra en plan mode con el contexto de `CLAUDE.md`.
- Subagente `reviewer`: revisa el diff contra los criterios de aceptación de la issue y las reglas de producto de `CLAUDE.md` (anonimización antes del LLM, citas verificadas, sin persistencia).
- Hook que ejecute `ruff` y `pytest` tras editar ficheros Python (o antes de cerrar la tarea).
- Documentar en `CLAUDE.md` cómo se usan.

## Criterios de aceptación
- [ ] `/issue` funciona sobre una issue real del repo.
- [ ] El subagente `reviewer` produce un informe sobre una PR de prueba.
- [ ] El hook bloquea si los tests fallan.

## Depende de
#1
