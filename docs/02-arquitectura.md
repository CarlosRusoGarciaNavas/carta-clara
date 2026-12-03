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
- Se descarta el texto vertical o girado (bandas del margen con el CSV o la firma electrónica): `pdfplumber` lo extrae invertido y la anonimización no podría reconocerlo.
- Texto pegado → directo.
- Normalización: espacios, saltos de línea, guiones de fin de línea. Se guarda el texto normalizado **anonimizado** como referencia para verificar citas.
- Límites: tamaño máximo y nº de páginas (control de coste).

### 2. Anonimización (local, antes de cualquier llamada externa)
- **Reglas** (regex) para lo estructurado: DNI/NIE, matrícula, código postal + dirección, nº de expediente, códigos de validación, usuario/contraseña, IBAN, email, teléfono de particulares.
- **NER** con Microsoft Presidio + modelo de spaCy en español para nombres de persona y direcciones.
- Se sustituye por marcadores (`[NOMBRE_1]`). No se rehidrata: la explicación no necesita los datos personales.
- **Control final**: si tras anonimizar alguna regla vuelve a detectar un identificador, no se llama al modelo.

#### Reglas y casos dudosos
Implementado en `anonymize.py` (`redact_identifiers`, `assert_clean`). Marcadores: `DNI`, `NIE`, `MATRICULA`, `IBAN`, `EMAIL`, `TELEFONO`, `CP`, `EXPEDIENTE`, `CSV`, `USUARIO`, `CONTRASENA`. El mismo valor recibe siempre el mismo marcador en una carta.

- **Propagación:** cuando una regla detecta un valor (por su formato o por su etiqueta), se anonimizan también todas sus demás apariciones en la carta, aunque no lleven etiqueta y aunque cambien espacios, puntos o guiones ("Nº DE EXPEDIENTE: 52731964" → también "denuncia-52731964"). No se propagan los valores de menos de 4 caracteres ("PIN: 12"), para no borrar números corrientes.
- **DNI/NIE enmascarado** como en las notificaciones oficiales (`***5137**`, `****7413*K`, `X***6402*R`): se anonimiza como `DNI` si tiene al menos dos asteriscos y tres cifras visibles. El control final usa exactamente las mismas reglas, y su error solo indica categorías y número, nunca los valores.

Se **conservan** los datos del organismo cuando se pueden distinguir:
- Teléfonos de servicio (900/901/902; los cortos como 060 o 012 no tienen formato de teléfono personal) y teléfonos en una **misma frase** que dice "atención al ciudadano", "información" o "teléfono de atención". Mencionar al organismo ("Ayuntamiento", "Policía Local" o su nombre) **no** basta: el teléfono del ciudadano suele aparecer junto a él.
- Emails con dominio institucional (`gob.es`, `dgt.es`, `gva.es`…) o con buzón de rol (`registro@`, `info@`, `atencion@`…) fuera de webmail gratuito (Gmail, Hotmail…).

Casos dudosos (ante la duda se anonimiza):
- El **código postal de la sede** se anonimiza siempre: no se distingue del CP del ciudadano.
- El **teléfono del organismo** sin una de esas frases (p. ej. "Policía Local: 96 251 00 01") se anonimiza: se pierde un dato útil, pero no se arriesga una fuga.
- Un **teléfono del ciudadano** en la misma frase que "información" o "atención al ciudadano" se conservaría por error. Es poco probable en estas cartas; se medirá con la métrica de fugas de las evals.
- La frase se delimita por `.`, `;`, `!`, `?`, `·`, `|` o salto de línea. Una abreviatura ("Tel. de atención") puede cortarla antes de tiempo; el efecto es anonimizar de más, nunca de menos. Por eso los valores de usuario y contraseña no incluyen la puntuación de cierre: si se la comieran, dos frases se unirían.
- Se conservan todos los **emails de dominio institucional**, también los nominales (p. ej. el de un instructor). No son del ciudadano, pero son datos personales; queda para revisar con las evals.
- **Matrículas antiguas** (`V-1234-AB`) solo se detectan en mayúsculas, para no confundir con texto normal; las anteriores a 1971 (solo dígitos) y las actuales con separadores con espacios (`1234 - BCD`) no se detectan.
- **Falsos positivos** aceptados (anonimizar de más): números de 5 dígitos entre 01000 y 52999 sin `€` → `CP`; año seguido de una sigla de 3 consonantes ("Resolución 2026 DGT") → `MATRICULA`; 7–8 cifras seguidas de una letra suelta ("pagó 20000000 a") → `DNI`.
- **Nº de expediente, CSV y credenciales** solo se detectan detrás de una etiqueta ("Expediente", "Denuncia nº", "CSV", "Usuario"…); sin ella no se detectan. "Denuncia" y "Boletín" solo cuentan como etiqueta con "nº" o con dos puntos, porque son palabras habituales de la carta. Las credenciales sin `:` solo se detectan si el valor contiene una cifra.
- No se valida la letra de control del DNI/NIE: una errata no debe dejar pasar el dato. Un DNI sin letra solo se detecta con su etiqueta (`DNI`, `NIF`).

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
