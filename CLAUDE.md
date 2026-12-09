# CLAUDE.md — Carta Clara

Explica en lenguaje claro cartas administrativas españolas (v1: **sanciones de tráfico**), con un veredicto ("¿tengo que hacer algo?") y cada dato respaldado por una **cita literal verificada por código**.

## Lee antes de trabajar
- `docs/01-prd.md` — qué entra en la v1 y qué **no** (sección "Fuera de alcance").
- `docs/02-arquitectura.md` — pipeline de 5 pasos y estructura del repo.
- `docs/adr/` — decisiones tomadas. No las contradigas; si una decisión ya no encaja, propón un ADR nuevo.
- `docs/corpus/casos-01-02.md` — los dos casos críticos y los errores que nunca deben ocurrir.

## Flujo de trabajo
- Se trabaja **una issue cada vez**, en una rama `issue-<n>-<slug>`, con una PR pequeña que cierre la issue (`Closes #<n>`).
- Empieza siempre en *plan mode*: lee la issue, propón un plan y espera aprobación antes de implementar.
- Cumple los **criterios de aceptación** de la issue; nada más.
- Cualquier idea fuera de la issue → propón crear una issue con la etiqueta `v2`. No la implementes.
- Si no está en el PRD, no existe para la v1.

## Reglas de producto (no negociables)
1. **Nunca** se envía al LLM texto sin anonimizar. El control de seguridad de `anonymize.py` debe ejecutarse antes de cada llamada.
2. **Nunca** se muestra un plazo, importe, obligación o recurso sin cita verificada por `verify.py`.
3. Los plazos se muestran **tal como los expresa la carta**; no se calculan fechas en la v1. Única excepción, la del ADR 009: si el plazo verificado de una opción (nunca de un recurso) contiene una sola fecha exacta (`dd/mm/aaaa`) tras una expresión de límite («fecha límite», «hasta el»…), el navegador añade los días que quedan y el `.ics`, siempre junto al plazo literal.
4. Ante la duda, el veredicto es `revisar`, nunca `no`.
5. Sin persistencia: no se guarda ni el documento ni la respuesta. Los logs no contienen texto de cartas.

## Datos
- **Nunca** se commitean cartas con datos personales. En `evals/corpus/` solo entran versiones anonimizadas.
- Los originales van en `private/` (ignorado por git).
- Las cartas sintéticas llevan `synthetic: true` en su gold y sus métricas se reportan aparte.

## Stack y comandos
Python 3.12 + FastAPI + Jinja/HTMX, `uv` para dependencias (Python fijado en `.python-version`, versiones en `uv.lock`).

```bash
uv sync                          # instalar dependencias (incluye el grupo dev)
uv run pre-commit install        # activar el hook de ruff (una vez por clon)
uv run pytest                    # tests deterministas
uv run ruff check . && uv run ruff format --check .
uv run python evals/run_evals.py # evals (usa la API del LLM: cuesta dinero) — disponible desde la issue #13
uv run fastapi dev src/carta_clara/web/app.py  # web
docker build -t carta-clara .    # imagen (detalles en docs/03-operacion.md)
docker run --rm -e ANTHROPIC_API_KEY=… -p 127.0.0.1:8000:8000 carta-clara
```

**Windows con Smart App Control:** bloquea los `.exe` sin firmar que `uv` genera en `.venv\Scripts` (error "os error 4551"), así que `uv run pytest` o `uv run pre-commit` fallan. Ejecuta las herramientas como módulos con el `python.exe` firmado (`uv run ruff` sí funciona):

```bash
uv run python -m pytest
uv run python -m pre_commit install
uv run python -m pre_commit run --all-files
uv run python -m fastapi dev src/carta_clara/web/app.py
uv run python -m uvicorn carta_clara.web.app:app --reload       # alternativa a la anterior
```

## Gasto de API
- **No lances evals ni ninguna otra llamada real al LLM sin permiso explícito en el mensaje del usuario**, que indique cartas, ejecuciones y presupuesto. Aprobar un plan que las mencione no basta.
- Tras cada ronda, informa de su gasto y del acumulado. Si el siguiente paso superaría el presupuesto, para y pregunta.
- **Nunca borres ficheros de `evals/results/`**, tampoco los de rondas intermedias o fallidas. Cada ronda se conserva con su `--note`.

## Claude Code en este repo
Configuración compartida en `.claude/` (los ajustes personales van en `.claude/settings.local.json`, ignorado). Comandos, subagentes y hooks se cargan al **iniciar sesión**; tras cambiarlos, abre una sesión nueva (o revisa los hooks con `/hooks`).

- **`/issue <n>`** (`.claude/commands/issue.md`): lee la issue con `gh`, crea o reutiliza la rama `issue-<n>-<slug>` desde `origin/main` y entra en plan mode para proponer un plan ceñido a los criterios de aceptación. Se para si hay cambios sin commitear.
- **Subagente `reviewer`** (`.claude/agents/reviewer.md`): pídele "usa el subagente reviewer sobre la PR #<n>" (o sin número, sobre la rama actual). Revisa el diff contra los criterios de aceptación de la issue y las reglas de producto, y devuelve un informe con veredicto `aprobar` / `cambios necesarios`. Solo lee.
- **Hooks** (`.claude/settings.json` → `.claude/hooks/run.sh` → `python_checks.py`):
  - Tras editar un `.py`: `ruff check` y `ruff format --check` sobre ese fichero; si fallan, Claude recibe el error y debe corregirlo.
  - Al terminar la tarea (Stop), si hay `.py` modificados: ruff sobre todo el repo y `pytest`. Si algo falla, **bloquea** el cierre. Si tras un reintento sigue fallando, informa y deja terminar (evita bucles).
  - Necesitan `uv` en el PATH o en `~/.local/bin`, y `bash` (Git Bash en Windows).

## Convenciones
- Código, identificadores, nombres de ficheros, docstrings y comentarios en **inglés**; documentación, prompts de producto y textos de la interfaz en **español**.
- Tipado en todo el código; modelos de datos con Pydantic (`schemas.py`).
- Las llamadas al LLM siempre pasan por `LLMClient`; en tests se usa un cliente falso, nunca la API real.
- Prompts versionados en `src/carta_clara/prompts/`, uno por fichero.
- Commits con Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`).
- Variables de entorno en `.env` (ignorado); ejemplo en `.env.example`.
