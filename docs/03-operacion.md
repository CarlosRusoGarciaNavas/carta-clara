# Carta Clara — Operación

Cómo ejecutar la app con Docker, qué límites aplica y qué habría que configurar antes de publicarla.

La v1 **no se publica** (ADR 005). El límite de gasto y el proxy del proveedor solo son obligatorios para el despliegue público, previsto en la v2 (#87).

## Ejecutar con Docker

```bash
docker build -t carta-clara .
docker run --rm -e ANTHROPIC_API_KEY=tu-clave -p 127.0.0.1:8000:8000 carta-clara
```

La app está en <http://localhost:8000>. El log muestra una línea `startup` con la dirección **dentro** del contenedor (`http://0.0.0.0:8000`), no la que hay que abrir.

- **`127.0.0.1:`** limita el acceso a tu equipo. Con `-p 8000:8000`, cualquiera de tu red podría usar la app y gastar tu clave.
- **Otro puerto:** cambia el primero, p. ej. `-p 127.0.0.1:9000:8000`.
- **Memoria:** reserva 1 GB (`--memory 1g` si quieres fijar el tope). Con PDF maliciosos se midió un pico de 734 MiB.
- **Tamaño de la imagen:** unos 230 MB comprimida y 700 MB en disco. Casi todo son spaCy, su modelo y NumPy.
- **Arranque:** el `Dockerfile` fija un solo worker y `--no-proxy-headers`. No los cambies: los límites por IP y por día dependen de ellos.
- **Límite por IP en local:** Docker puede presentar todas las conexiones con la misma IP, así que los 10 envíos por hora pueden ser compartidos. Reiniciar el contenedor los pone a cero.
- **Contenido:** la imagen solo lleva la app y sus dependencias. `.dockerignore` es una lista de permitidos: `.env`, `private/` y el corpus no entran ni en el contexto de build.

## Límite de gasto en Anthropic (obligatorio antes de publicar)

La app limita los envíos por IP y las cartas al día, pero esos contadores se ponen a cero al reiniciar y no conocen el coste real. El tope definitivo se pone en la cuenta del proveedor.

1. En la [Claude Console](https://platform.claude.com), crea un **workspace solo para producción**. No uses el predeterminado: su límite puede no contar ni frenar parte del uso.
2. Crea una **clave de API de ese workspace** y úsala solo en el servidor, en `ANTHROPIC_API_KEY`. Para desarrollo y evals, usa otra clave de otro workspace: así no consumen el presupuesto de la demo.
3. En [Spend limits](https://platform.claude.com/spending/spend-limits), dentro de **Workspace limits**, elige el workspace y fija su **Monthly spend limit**. Empieza con la cantidad que estés dispuesto a perder en un mes malo.
4. En la misma página, fija también el **Monthly spend limit** de la organización, como segunda barrera.
5. Añade un aviso por correo en **Email notifications** por debajo del tope, para enterarte antes de que se corte. Solo está disponible si Anthropic factura directamente a la organización.

**Al llegar al tope**, la API rechaza las llamadas (400 si es un límite fijado por ti, 429 si es el de tu nivel de uso). La app muestra "No hemos podido analizar la carta en este momento" (`fallo_llm`, HTTP 503) hasta que subas el límite o empiece el mes siguiente.

Fuentes, consultadas el 2026-12-06: [límites de la API](https://platform.claude.com/docs/en/api/rate-limits) y [workspaces](https://platform.claude.com/docs/en/manage-claude/workspaces).

## Límites de la app

| Límite | Valor | Respuesta | Dónde se cambia |
|---|---|---|---|
| Envíos por IP | 10 por hora | 429 con `Retry-After` | `RATE_LIMIT`, `RATE_WINDOW_SECONDS` (`web/protection.py`) |
| Cartas al día en toda la demo | 100 por día (UTC); solo cuentan las que llegan al LLM | 503 con `Retry-After` | Variable de entorno `CARTA_CLARA_DAILY_LIMIT` del servidor, no en `.env` (`0` detiene los análisis) |
| Tamaño de la petición | 6 MB | 413 | `MAX_BODY_BYTES` (`web/protection.py`) |
| Tamaño del PDF | 5 MB | 422 | `IngestLimits` (`ingest.py`) |
| Páginas del PDF | 10 | 422 | `IngestLimits` |
| Longitud del texto (pegado o del PDF) | 30 000 caracteres | 422 | `IngestLimits` |
| Tiempo para leer un PDF | 10 s | 422 (`pdf_sin_tiempo`) | `IngestLimits` |
| Memoria para leer un PDF | 384 MB | 422 (`pdf_sin_memoria`) | `IngestLimits` |
| PDF a la vez | 1; los demás esperan hasta 10 s | 503 (`servidor_ocupado`) | `_pdf_turn` (`ingest.py`); la espera, `IngestLimits` |

- En el límite por IP cuentan todos los envíos, también los que acaban en error. Los rechazados con 429 no alargan la espera.
- Los contadores por IP y por día están en memoria: se ponen a cero al reiniciar y **exigen un solo worker**. Con `n` workers, cada límite real sería hasta `n` veces mayor.
- Cada PDF se lee en un proceso aparte. El contenedor necesita la memoria de la app **más 384 MB**; con menos, el sistema podría matar la app antes de que actúe el límite.

## Proxy del proveedor: `CARTA_CLARA_TRUSTED_PROXY_HOPS`

En un PaaS, la conexión llega desde su proxy, y la IP del visitante va en `X-Forwarded-For`. Esta variable indica **cuántos proxies de confianza hay delante** de la app. Se define en el entorno del servidor (no se lee de `.env`).

- `0` (por defecto): se usa la IP de la conexión. Detrás de un proxy, todos los visitantes compartirían el mismo límite.
- `n`: se usa la n-ésima IP de la cabecera empezando por la derecha. Lo que hay más a la izquierda lo puede inventar el visitante.

Arranca uvicorn con **`--no-proxy-headers`** (el `Dockerfile` ya lo hace) y no definas `FORWARDED_ALLOW_IPS`. Por defecto, uvicorn sustituye la IP de la conexión por la de `X-Forwarded-For` si quien conecta es de confianza (`127.0.0.1`, o todos con `FORWARDED_ALLOW_IPS=*`), y una cabecera falsa se saltaría el límite.

Un valor **mayor** que el real permite saltarse el límite con una cabecera falsa. Compruébalo tras desplegar: envía 11 veces el formulario vacío con un `X-Forwarded-For` distinto cada vez; la última respuesta debe ser 429.

## Logs

Una línea JSON por evento, en la salida de error:

| Evento | Contenido |
|---|---|
| `startup` | La app está lista. URL en la que escucha, tomada de `UVICORN_HOST` y `UVICORN_PORT` (las define el `Dockerfile`); `null` si no están definidas |
| `pipeline` | Estado, tipo de error y traza: duraciones, modelos, número de marcadores y campos descartados con su motivo |
| `llm_call` | Modelo, tokens (también los escritos y leídos de la caché), latencia y motivo de parada |
| `request_rejected` | Código HTTP (429, 413, 400, o 503 si se alcanzó el límite diario) |
| `pdf_unexpected_error` | Fallo inesperado al leer un PDF: clase de la excepción y fichero, línea y función, o el código de salida si el proceso murió sin responder |
| `unhandled_error` | Clase de la excepción y fichero, línea y función; nunca su mensaje, que puede citar la carta |

No contienen texto de cartas, respuestas del modelo ni IP. Por eso la app desactiva el log de acceso de uvicorn y sus mensajes informativos (los de WebSocket llevan la IP), la telemetría de FastAPI y los logs de depuración del SDK de Anthropic. El proveedor de alojamiento puede guardar su propio log de acceso con la IP: hay que revisarlo al elegirlo.
