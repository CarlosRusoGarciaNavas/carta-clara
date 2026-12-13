# Evals — corpus y respuestas esperadas (gold)

```
evals/
├── corpus/   # cartas, una por fichero: <id>.txt (anonimizadas o sintéticas)
├── gold/     # respuesta esperada anotada a mano: <id>.yaml
├── results/  # resultados de run_evals.py: <fecha>.json + <fecha>.md
├── jargon.yaml   # jerga jurídica que no puede aparecer sin explicación
├── prices.yaml   # precios por modelo (USD por millón de tokens) para el coste
└── run_evals.py  # runner de evaluaciones
```

Cada carta tiene dos ficheros con el mismo `id`: `corpus/<id>.txt` y `gold/<id>.yaml`. El `id` va en minúsculas, con cifras y guiones: `caso-NN` (reales), `publico-NN` (impresos oficiales) y `sintetico-NN`.

## Composición

| Tipo | Reales | Públicas | Sintéticas | Total |
|---|---|---|---|---|
| `denuncia` | 1 | 2 | 5 | 8 |
| `resolucion_sancionadora` | 0 | 2 | 4 | 6 |
| `resolucion_estimatoria` | 1 | 0 | 3 | 4 |
| `requerimiento_identificacion` | 0 | 1 | 3 | 4 |
| **Tráfico** | **2** | **5** | **15** | **22** |
| `otro` (no soportadas) | 0 | 1 | 5 | **6** |

- El origen de cada carta está en el campo `origin` de su gold.
- Las **públicas** son impresos en blanco del Ayuntamiento de Barcelona. Solo entran sus páginas 1 y 2, en castellano: las demás son bilingües, repiten avisos legales o llevan el nombre de un cargo.
- No hay cartas del Tablón Edictal Único: sus anuncios son listados con datos de personas reales.

## Anonimización

### Cartas reales y públicas

- **Los originales no se versionan nunca.** Se guardan en `private/` (ignorado por git).
- En `corpus/` solo entra el texto anonimizado. Cada dato personal se sustituye por un marcador numerado: `[NOMBRE_1]`, `[MATRICULA_1]`, `[USUARIO_1]`… El mismo dato lleva siempre el mismo marcador dentro de una carta.
- Los identificadores con formato reconocible se anonimizan con `anonymize.redact_identifiers`. Los nombres, las direcciones y lo que las reglas no cubran se sustituyen a mano.
- Cada texto se revisa a mano y debe pasar `anonymize.assert_clean`.
- El texto se guarda tal como lo daría el paso de ingesta, con sus errores de OCR si los tiene: el corpus mide el pipeline con cartas reales.

### Cartas sintéticas

Se guardan **sin anonimizar**, con identificadores ficticios, y su gold lista cada valor en `pii`. Así se mide si la anonimización deja escapar alguno. Los valores no pueden coincidir con los de nadie:

- DNI y NIE con letra correcta, pero de rangos no expedidos (`99…`, `Z99…`).
- Matrículas de series que no existen todavía (`ZXT`, `ZKR`…).
- IBAN con un código de banco inexistente (`0000`), emails de `example.com`, teléfonos `600 000 0NN` y códigos postales acabados en `999` o `998`.
- Nombres y municipios inventados. La DGT, la Agencia Tributaria y la Seguridad Social aparecen como emisores, pero el texto no copia ninguna carta suya.

Si una carta destapa una fuga, se corrige la anonimización, no la carta.

## Formato del gold

El esquema es `GoldCase`, en `src/carta_clara/schemas.py`. No se admiten campos desconocidos.

| Campo | Tipo | Significado |
|---|---|---|
| `id` | texto | Igual que el nombre del fichero. |
| `source` | `real` · `publico` · `teu` · `sintetico` | Origen: carta propia, modelo público, Tablón Edictal Único o sintética. |
| `origin` | texto | De dónde sale la carta: URL y fecha de consulta, o a partir de qué se escribió. |
| `synthetic` | bool | `true` solo si `source: sintetico`. Sus métricas se reportan aparte. |
| `supported` | bool | Si la v1 debe explicar la carta (`false` = debe rechazarla). |
| `complete` | bool (por defecto `true`) | `false` si al texto le faltan páginas de la carta original. |
| `document_type` | `denuncia` · `resolucion_sancionadora` · `resolucion_estimatoria` · `requerimiento_identificacion` · `otro` | Tipo de carta. |
| `verdict.action` | `si` · `no` · `revisar` | ¿Tiene que hacer algo quien la recibe? |
| `verdict.quotes[]` | lista (por defecto vacía) | Frases literales que **deciden** el veredicto, completas e igual de válidas. La cita mostrada tiene que contener entera al menos una. |
| `options[]` | lista | Opciones de quien recibe la carta: `description`, `deadline_text` (plazo tal como lo dice la carta), `deadline_date` (fecha límite explícita tal como aparece; nunca calculada), `amount` (importe de esa opción tal como aparece), `exclusive`, `mandatory` (obligatoria en su supuesto, p. ej. identificar al conductor), `quote` (cita clave, o `null` si el texto no la tiene legible) y `must_mention` (datos que la descripción mostrada debe incluir; cada uno es un texto o una lista de redacciones equivalentes). |
| `amount` | objeto o `null` | `value` tal como aparece (`null` si no se puede leer), `legible` y `quote`. |
| `appeals[]` | lista | Recursos que menciona la carta: `kind`, `deadline_text`, `optional` (siempre `true`: nadie está obligado a recurrir) y `quote`. |
| `must_not[]` | lista de textos (mínimo 1) | Errores que el sistema no debe cometer con esta carta. |
| `not_stated_must_not[]` | lista de textos (por defecto vacía) | Datos que la carta **sí** da, con las palabras de la carta (`puntos`): ninguna frase de "la carta no indica…" puede nombrarlos. |
| `pii[]` | lista | Datos personales de la carta: `category`, `marker` y, **solo en las sintéticas** (donde es obligatorio), `value`: el identificador ficticio tal como aparece. En las demás `value` está prohibido, para que nunca entre un dato real. Incluye los datos del organismo que las reglas también anonimizan. |

Categorías de `pii`: `DNI`, `NIE`, `IBAN`, `EMAIL`, `TELEFONO`, `MATRICULA`, `EXPEDIENTE`, `CSV`, `CP`, `USUARIO`, `CONTRASENA`, `REFERENCIA` (referencias de la carta de pago), `NOMBRE`, `DIRECCION` y, para los detalles que identifican un caso real, `AGENTE` (número de agente), `DECRETO`, `RESOLUCION` (números de decreto y de resolución) y `MODELO` (modelo del vehículo).

Todas las citas, plazos, fechas e importes deben aparecer literalmente en `corpus/<id>.txt` (comprobación de `verify.quote_in_text`).

Criterios de anotación:

- **"No hacer nada"** es una opción solo en las denuncias. En una resolución sancionadora o un requerimiento, la consecuencia de no actuar va en la acción obligatoria.
- **Recursos:** siempre `optional: true`, también contra una sanción. El esquema rechaza otro valor y el runner marca como fallo crítico un recurso mostrado como obligatorio.
- **No soportadas:** `verdict.action: revisar`, sin opciones, importe ni recursos, porque la v1 no las explica.

### Ejemplo

```yaml
id: caso-x
source: real
origin: Carta propia, anonimizada.
synthetic: false
supported: true
document_type: denuncia
verdict:
  action: si
  quotes:
    - "De no abonar la multa, la denuncia tendrá efecto de resolución"
options:
  - description: Pagar con reducción del 50 %
    deadline_text: 20 días naturales
    exclusive: true
    quote: "podrá ABONARLA con el 50% de bonificación"
    must_mention:
      - [renuncias a alegar, ya no puedes alegar]
amount:
  value: null
  legible: false
appeals: []
must_not:
  - Inventar el importe si no se puede leer.
pii:
  - category: MATRICULA
    marker: "[MATRICULA_1]"
```

## Validación

```bash
uv run python -m pytest tests/test_gold.py
```

Para cada gold, el test comprueba que valida contra el esquema y que existe su texto. También comprueba que todas las citas, plazos, fechas, importes y términos de `not_stated_must_not` están en el texto, y que los literales siguen ahí después de anonimizar.

- **Reales y públicas:** el texto pasa `assert_clean` y sus marcadores coinciden exactamente con `pii`.
- **Sintéticas:** cada `value` está en el texto, no queda ningún identificador con formato sin anotar y ninguno sobrevive a la anonimización.

## Runner de evaluaciones

```bash
uv run python evals/run_evals.py                      # todas las cartas, 3 ejecuciones
uv run python evals/run_evals.py --runs 5             # más ejecuciones por carta
uv run python evals/run_evals.py --cases caso-01,caso-02 --runs 1  # solo esas cartas
uv run python evals/run_evals.py --model claude-opus-5-5 --model-classify claude-sonnet-5-5
uv run python evals/run_evals.py --rescore evals/results/2026-12-05T1020.json  # sin API
```

Usa la API real del LLM: **cuesta dinero**. Por defecto toma los modelos de `CARTA_CLARA_MODEL_CLASSIFY` / `CARTA_CLARA_MODEL_EXTRACT` (o los de `llm.py`); `--model` cambia el de extracción y `--model-classify` el de clasificación. `--cases` limita la ronda a las cartas indicadas, separadas por comas; si alguna no existe, da error antes de llamar a la API. En los tests se usa `FakeLLMClient` (`tests/test_run_evals.py`).

Cada carta se explica `--runs` veces (por defecto 3): la API no admite temperatura (ADR 007), así que la variabilidad se mide. Escribe `results/<AAAA-MM-DD>T<HHMM>.json` (todas las ejecuciones) y `results/<AAAA-MM-DD>T<HHMM>.md` (resumen para el README), con la hora de inicio de la ronda para que dos rondas del mismo día no se pisen; si ya hay resultados de ese minuto, añade los segundos (`T<HHMMSS>`). La clave del LLM se lee del entorno o de `.env` (sin sobrescribir el entorno), igual que en `scripts/smoke_llm.py`. Cada ejecución guarda la salida del pipeline (clasificación, explicación verificada con sus descartes y traza) junto a sus métricas. Esa salida solo cita el corpus, que ya está anonimizado y versionado. Lo enviado al LLM (prompt y carta anonimizada completa) se guarda solo en memoria para comprobar las fugas y **nunca se escribe**.

**Volver a puntuar sin API.** `--rescore <fichero>.json` recalcula, con el gold y las reglas de comparación actuales, el veredicto, la clasificación, los plazos u obligaciones inventados, no esperados y omitidos y las métricas de lenguaje claro de cada ejecución guardada (la carta se vuelve a anonimizar en local), y reescribe ese `.json` y su `.md`. Lo que solo se pudo medir durante la ejecución (fugas, recomprobación de citas, descartes, latencia, tokens y coste) se conserva tal cual. Sirve para corregir el gold o el emparejado sin volver a pagar las llamadas. Con `--note "…"` se añade (o, al repuntuar, se cambia) una nota que aparece bajo el título del resumen.

**Código de salida.** Después de guardar los resultados, el runner termina con 1 si hay algún fallo crítico 🔴 o error del pipeline, también con `--rescore`. Los avisos ⚠️ no cuentan. Con argumentos incorrectos termina con 2.

### En GitHub Actions

El workflow `evals.yml` lanza las evals en GitHub. Solo se ejecuta a mano, porque cuesta dinero: una ronda completa (todas las cartas, 3 ejecuciones) ronda los 2 $ con los modelos por defecto.

- **Desde la web:** Actions → Evals → *Run workflow*. Los tres campos son opcionales y equivalen a las opciones del runner: `cases` (por defecto, todas), `runs` (por defecto, 3) y `model` (extracción).
- **Desde la terminal:** `gh workflow run evals.yml` o, para una prueba barata, `gh workflow run evals.yml -f cases=caso-01,caso-02 -f runs=1`.

El resumen aparece en la página de la ejecución. El artefacto `evals` contiene el `.md` y el `.json`, que sirve para `--rescore`. La ronda no se guarda en `results/`: para versionarla, descarga el artefacto y haz commit de los dos ficheros.

Necesita el secreto `ANTHROPIC_API_KEY` en el repositorio (`gh secret set ANTHROPIC_API_KEY`), con la clave de desarrollo y evals, no la de producción (`docs/03-operacion.md`).

El job queda en rojo si hay algún fallo crítico 🔴 o error del pipeline; el resumen y el artefacto se publican igualmente. Los avisos ⚠️ no lo ponen en rojo.

### Métricas

Reales y sintéticas se agregan por separado.

| Métrica | Cómo se calcula |
|---|---|
| Veredicto correcto | Una carta acierta si el veredicto coincide con el gold en **todas** sus ejecuciones. Se cuentan aparte las cartas con veredicto inestable. |
| Veredicto `no` incorrecto 🔴 | Ejecuciones con `no` cuando el gold no es `no`. Fallo crítico. |
| Plazos u obligaciones inventados 🔴 | Opción mostrada sin pareja en el gold, recurso mostrado como obligatorio (con o sin pareja) o plazo que no coincide con el de su pareja, **cuando lo mostrado no está en la carta** (su cita o su plazo no aparecen en el texto anonimizado que recibe el LLM). La verificación de citas lo impide; la métrica vigila que siga siendo así. Fallo crítico. |
| Plazos u obligaciones no esperados 🔴 | Los mismos casos **cuando lo mostrado sí está en la carta**, pero el gold no lo incluye o lo prohíbe: p. ej., en una denuncia, el recurso contencioso-administrativo contra la resolución que llegará después. Fallo crítico. |
| Plazos u obligaciones omitidos | Opciones y recursos del gold sin pareja, y plazos del gold cuya pareja no muestra plazo. Tasa sobre el total de opciones, recursos y plazos del gold. |
| Citas verificadas | Citas mostradas que aparecen literalmente en el texto anonimizado enviado al LLM (lo garantiza `verify.py`; aquí se recomprueba). |
| Clasificación | Soportado / no soportado frente al gold, por ejecución. Además, tipo de documento correcto y matriz de confusión en el JSON. |
| Fugas 🔴 | Ver abajo. Fallo crítico. |
| Datos descartados | Recuento por motivo de la verificación (`cita_no_encontrada`, `valor_fuera_de_cita`, `cifra_fuera_de_cita`, `cifra_fuera_de_carta`, `sin_opciones_verificadas`), sacado de la traza. |
| Latencia y coste | `trace.total_ms` y por paso; tokens de cada llamada (entrada sin caché, escritos en caché, leídos de caché y salida) × `prices.yaml`. Las cartas van seguidas, así que el coste medio es con la caché caliente; una carta suelta cuesta más. Un modelo sin precio da coste vacío. |

**Emparejado con el gold.** Una opción (o recurso) mostrada se empareja con una del gold del mismo tipo si sus citas comparten una secuencia seguida de palabras de al menos la mitad de la cita más corta (normalizadas como en `verify`); el emparejado es uno a uno, de mayor a menor parecido. Si la carta repite la opción y se cita la otra frase, se empareja por su plazo o, **si se muestra sin plazo**, por su acción (solo alegar e identificar al conductor, si la cita habla de esa acción y la descripción no lleva cifras). En este último caso, el plazo que falta cuenta como omitido, no como opción no esperada; un plazo distinto sigue siendo crítico. Un plazo coincide si, en forma canónica (`verify.canonical`: "VEINTE DIAS" ≡ "20 días"), uno contiene al otro y coincide con el `deadline_text` **o** con el `deadline_date` del gold ("Fecha límite: 23/04/2026" ≡ `23/04/2026`).

**Fugas.** Se comprueba lo que salió hacia el LLM (no las llamadas bloqueadas por `assert_clean`):
- `reglas:<CAT>`: las reglas de anonimización detectan un identificador;
- `marcador_perdido:<marcador>`: un marcador del gold que está en el corpus no llega al LLM;
- `valor:<marcador>`: el valor ficticio de un dato de `pii` aparece en lo enviado (también con espacios, puntos o guiones distintos).

Límite: las cartas reales y públicas ya están anonimizadas y su gold solo guarda marcadores, así que con ellas la métrica no puede ver un dato que se escape. La métrica de fugas real es la comprobación de valores, que solo se hace en las sintéticas.

### Lenguaje claro

Cuatro métricas por código. Si fallan se marcan con ⚠️; no son fallos críticos.

| Métrica | Cómo se calcula |
|---|---|
| Jerga sin explicar (objetivo: 0) | Términos de `jargon.yaml` que aparecen en un texto escrito por el modelo (`verdict.sentence`, `what_it_is`, `options[].description`, `where[].channel`, `appeals[].kind`, `not_stated`) sin ninguna de sus explicaciones **en el mismo campo**: "contencioso-administrativo" necesita "juez", "juzgado" o "tribunal". Las citas y los valores literales no se miran. |
| Frases de "la carta no indica…" que no son un dato ausente (objetivo: 0) | Frases de `not_stated` que no empiezan por "La carta no indica" (o "no dice", "no se puede leer"), que nombran un dato de `not_stated_must_not` o que añaden una cifra o un comentario (`:`, `;`, "pero", "aunque"). |
| Cita del veredicto completa y decisiva (objetivo: 100 %) | Ejecuciones cuya cita del veredicto contiene entera alguna de las `verdict.quotes` del gold (normalizadas como en `verify`). Sin cita o con error del pipeline, falla. No se mide en las cartas no soportadas ni si el gold no tiene cita. |
| Datos obligatorios que faltan en la descripción de una opción (objetivo: 0) | Datos de `must_mention` que no están, en ninguna de sus redacciones, en la descripción de la opción emparejada (palabras enteras, normalizadas). Una opción del gold que no se muestra cuenta como omitida, no aquí. |

Límites: la lista de jerga es cerrada, así que un término que no esté en ella no se detecta; la explicación se reconoce por palabras clave, no por su calidad; y un dato que la carta sí da solo se detecta en `not_stated` si está anotado en el gold. Por eso conviene leer las salidas de cada ronda.

### Resumen

El Markdown empieza por los **fallos críticos** (🔴: veredicto `no` incorrecto, plazos u obligaciones inventados o no esperados, fugas), sigue con la tabla de métricas del PRD (reales, sintéticas, objetivo y estado: 🔴 crítico, ⚠️ no cumple, ✅ cumple), la de lenguaje claro con la lista de sus fallos, otros datos (estabilidad, tipo de documento, descartes, errores, latencia, coste) y una tabla por carta.
