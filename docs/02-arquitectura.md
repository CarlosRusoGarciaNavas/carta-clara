# Carta Clara — Arquitectura v1

> Estado: **aprobada** (2026-12-03). Base: `01-prd.md` (aprobado). Decisiones en `adr/`.

## Visión general

Una sola aplicación web (un contenedor) con un pipeline de 5 pasos. El LLM solo interviene en 2 de ellos; todo lo que se puede garantizar por código se hace por código.

```
PDF / texto
   │
   ▼
1. Ingesta ──────────────► texto normalizado            (código)
   │
   ▼
2. Anonimización ────────► texto con [NOMBRE_1], [DNI_1]…  (código, local)
   │                       └─ control: si queda un DNI/matrícula → abortar
   ▼
3. Clasificación ────────► soportado / no soportado + tipo  (LLM pequeño)
   │        └─ no soportado → respuesta "aún no soportado"
   ▼
4. Extracción estructurada ► JSON validado con Pydantic    (LLM)
   │
   ▼
5. Verificación de citas ─► se eliminan datos sin cita real (código)
   │                       └─ si cae la evidencia del veredicto → "revisa"
   ▼
Presentación: veredicto primero, después el detalle con citas
```

## Pasos

### 1. Ingesta
- PDF → texto con `pdfplumber`. Si el PDF no tiene capa de texto (escaneado) → mensaje "PDF escaneado no soportado en v1".
- Texto pegado → directo.
- Normalización: espacios, saltos de línea, guiones de fin de línea. Se guarda el texto normalizado **anonimizado** como referencia para verificar citas.
- Límites: tamaño máximo y nº de páginas (control de coste).

### 2. Anonimización (local, antes de cualquier llamada externa)
- **Reglas** (regex) para lo estructurado: DNI/NIE, matrícula, código postal + dirección, nº de expediente, códigos de validación, usuario/contraseña, IBAN, email, teléfono de particulares.
- **NER** con Microsoft Presidio + modelo de spaCy en español para nombres de persona y direcciones.
- Se sustituye por marcadores (`[NOMBRE_1]`). No se rehidrata: la explicación no necesita los datos personales.
- **Control final**: si tras anonimizar alguna regla vuelve a detectar un identificador, no se llama al modelo.

### 3. Clasificación (LLM pequeño y barato)
- Salida: `soportado` (bool), `tipo_documento` (denuncia, resolución sancionadora, resolución estimatoria/archivo, requerimiento de identificación, otro), `emisor`, `confianza`.
- No soportado → se responde sin pasar al paso 4.

### 4. Extracción estructurada (LLM)
Esquema (Pydantic), resumido:
```
veredicto: { accion: "si" | "no" | "revisar", frase: str, cita: str }
que_es: str
opciones: [ { descripcion, plazo_texto, excluyente: bool, cita } ]
importe / puntos: { valor, cita } | null
donde: [ { canal, cita } ]
recursos: [ { tipo, plazo_texto, opcional: bool, cita } ]
no_indicado: [ str ]          # "la carta no indica…"
```
- Instrucción clave del prompt: plazos **tal como los dice la carta**; los recursos contra una resolución favorable son opcionales; si un dato no aparece, va a `no_indicado`.

### 5. Verificación de citas (código)
- Cada `cita` se busca en el texto anonimizado: coincidencia **exacta** tras normalizar ambos textos (NFKC, comillas y guiones unificados, palabras partidas a final de línea unidas, espacios colapsados, sin mayúsculas ni tildes). Sin coincidencia aproximada: un "20" por un "30" o un "NO" que falta cambian el significado (ADR 006).
- Dato sin cita verificada → **se descarta** y se registra.
- Si se descarta la cita del veredicto → el veredicto pasa a `revisar` ("puede haber algo que hacer; revisa la carta o consulta al organismo").

### Presentación
- Página única: subir PDF o pegar texto → resultado.
- Orden fijo: veredicto → qué es → opciones con plazo y cita → dónde → recursos → "la carta no indica…" → avisos (no es asesoramiento legal, no se guarda nada).

## Evaluaciones

```
evals/
├── corpus/            # cartas anonimizadas (.txt / .pdf)
├── gold/              # respuestas esperadas anotadas a mano (.yaml)
├── run_evals.py       # ejecuta el pipeline sobre el corpus y calcula métricas
└── results/           # resultados por fecha + resumen para el README
```
- Métricas del PRD: veredicto correcto, plazos/obligaciones inventados y omitidos, citas verificadas, clasificación, fugas de datos personales.
- Fugas: se comprueba por código que ningún identificador del gold aparece en lo enviado al LLM.
- Sintéticas separadas: resultados reportados aparte.
- Ejecución: local con un comando y en GitHub Actions bajo demanda (`workflow_dispatch`) para controlar coste.

## Stack

| Pieza | Elección | ADR |
|---|---|---|
| Lenguaje y backend | Python 3.12 + FastAPI | 001 |
| Frontend | Plantillas Jinja + HTMX (sin build de frontend) | 001 |
| LLM | Claude vía API: modelo pequeño para clasificar, intermedio para extraer; salida estructurada | 002 |
| Anonimización | Presidio + spaCy (es) + regex propias | 003 |
| Verificación de citas | Código propio (coincidencia exacta tras normalizar) | 004, 006 |
| PDF | `pdfplumber` | — |
| Validación | Pydantic | — |
| Tooling | `uv`, `ruff`, `pytest`, pre-commit | — |
| Despliegue | Docker en un PaaS con plan gratuito o barato | 005 |

## Seguridad y coste

- Sin base de datos ni almacenamiento: todo en memoria durante la petición.
- Logs sin texto de cartas (solo métricas y errores).
- Límite por IP y límite de gasto mensual en la cuenta del proveedor del LLM.
- La API key solo en el servidor, como variable de entorno.

## Estructura del repo

```
/
├── CLAUDE.md
├── README.md
├── src/carta_clara/
│   ├── ingest.py
│   ├── anonymize.py
│   ├── classify.py
│   ├── extract.py
│   ├── verify.py
│   ├── schemas.py
│   ├── prompts/
│   └── web/            # FastAPI + plantillas
├── tests/              # tests deterministas (anonimización, verificación, ingesta)
├── evals/
├── docs/
│   ├── 00-descubrimiento.md
│   ├── 01-prd.md
│   ├── 02-arquitectura.md
│   └── adr/
├── Dockerfile
└── .claude/
```
