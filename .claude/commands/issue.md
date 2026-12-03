---
description: Empieza a trabajar en una issue — la lee, crea la rama issue-<n>-<slug> y propone un plan en plan mode
argument-hint: <n>
allowed-tools: Bash(gh issue view:*), Bash(git fetch:*), Bash(git switch:*), Bash(git status:*), Bash(git branch:*), Read, Glob, Grep
---

Vas a empezar a trabajar en la issue **#$ARGUMENTS** siguiendo el flujo de `CLAUDE.md`.

1. **Lee la issue:** `gh issue view $ARGUMENTS`. Quédate con el título, el objetivo, las tareas, los **criterios de aceptación** y la sección "Depende de".
   - Si `$ARGUMENTS` está vacío o no es un número, para y pide el número de issue.
   - Si la issue está cerrada, avísame y para.
   - Si depende de issues que siguen abiertas (compruébalo con `gh issue view <m>`), avísame antes de seguir.

2. **Comprueba el árbol de trabajo:** `git status --porcelain`. Si hay cambios sin commitear, para y avísame; no muevas ni descartes nada.

3. **Calcula el slug** a partir del título: minúsculas, sin tildes ni signos, solo las palabras clave (sin artículos ni preposiciones), en kebab-case y con 5 palabras como máximo. Ejemplo: "Definir los esquemas de datos del pipeline (Pydantic)" → `esquemas-datos-pipeline`.

4. **Crea la rama** desde `main` actualizado:
   - `git fetch origin`
   - Si la rama `issue-$ARGUMENTS-<slug>` (o cualquier `issue-$ARGUMENTS-*`, compruébalo con `git branch --list "issue-$ARGUMENTS-*"`) ya existe, cámbiate a ella con `git switch`.
   - Si no, `git switch --no-track -c issue-$ARGUMENTS-<slug> origin/main`.

5. **Carga el contexto:** `CLAUDE.md` ya está en tu contexto. Lee lo que la issue necesite de `docs/01-prd.md` (incluida "Fuera de alcance"), `docs/02-arquitectura.md`, los ADR relevantes de `docs/adr/` y `docs/corpus/casos-01-02.md` si la issue toca el pipeline o las evals. Revisa el código existente que vayas a tocar.

6. **Entra en plan mode** (herramienta `EnterPlanMode`) y propón un plan que:
   - cumpla los criterios de aceptación de la issue y nada más;
   - no contradiga ningún ADR ni las reglas de producto de `CLAUDE.md`;
   - incluya cómo vas a verificar cada criterio de aceptación;
   - liste aparte las ideas fuera de alcance como propuestas de issue con la etiqueta `v2` (sin implementarlas).

   No implementes nada hasta que apruebe el plan.
