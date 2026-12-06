# Evals — corpus y respuestas esperadas (gold)

```
evals/
├── corpus/   # cartas anonimizadas, una por fichero: <id>.txt
├── gold/     # respuesta esperada anotada a mano: <id>.yaml
├── results/  # resultados de run_evals.py: <fecha>.json + <fecha>.md
├── prices.yaml   # precios por modelo (USD por millón de tokens) para el coste
└── run_evals.py  # runner de evaluaciones
```

Cada carta tiene dos ficheros con el mismo `id`: `corpus/<id>.txt` y `gold/<id>.yaml`. El `id` va en minúsculas, con cifras y guiones (`caso-01`).

## Anonimización

- **Los originales no se versionan nunca.** Se guardan en `private/` (ignorado por git).
- En `corpus/` solo entra el texto anonimizado. Cada dato personal se sustituye por un marcador numerado: `[NOMBRE_1]`, `[MATRICULA_1]`, `[USUARIO_1]`… El mismo dato lleva siempre el mismo marcador dentro de una carta.
- Los identificadores con formato reconocible se anonimizan con `anonymize.redact_identifiers`. Los nombres, las direcciones y lo que las reglas no cubran se sustituyen a mano.
- Cada texto se revisa a mano y debe pasar `anonymize.assert_clean`.
- El texto se guarda tal como lo daría el paso de ingesta, con sus errores de OCR si los tiene: el corpus mide el pipeline con cartas reales.

## Formato del gold

El esquema es `GoldCase`, en `src/carta_clara/schemas.py`. No se admiten campos desconocidos.

| Campo | Tipo | Significado |
|---|---|---|
| `id` | texto | Igual que el nombre del fichero. |
| `source` | `real` · `publico` · `teu` · `sintetico` | Origen: carta propia, modelo público, Tablón Edictal Único o sintética. |
| `synthetic` | bool | `true` solo si `source: sintetico`. Sus métricas se reportan aparte. |
| `supported` | bool | Si la v1 debe explicar la carta (`false` = debe rechazarla). |
| `complete` | bool (por defecto `true`) | `false` si al texto le faltan páginas de la carta original. |
| `document_type` | `denuncia` · `resolucion_sancionadora` · `resolucion_estimatoria` · `requerimiento_identificacion` · `otro` | Tipo de carta. |
| `verdict.action` | `si` · `no` · `revisar` | ¿Tiene que hacer algo quien la recibe? |
| `verdict.quote` | texto o `null` | Cita literal que respalda el veredicto. |
| `options[]` | lista | Opciones de quien recibe la carta: `description`, `deadline_text` (plazo tal como lo dice la carta), `deadline_date` (fecha límite explícita tal como aparece; nunca calculada), `amount` (importe de esa opción tal como aparece), `exclusive`, `mandatory` (obligatoria en su supuesto, p. ej. identificar al conductor) y `quote` (cita clave, o `null` si el texto no la tiene legible). |
| `amount` | objeto o `null` | `value` tal como aparece (`null` si no se puede leer), `legible` y `quote`. |
| `appeals[]` | lista | Recursos que menciona la carta: `kind`, `deadline_text`, `optional` (`true` si no hace falta, p. ej. ante una resolución favorable) y `quote`. |
| `must_not[]` | lista de textos (mínimo 1) | Errores que el sistema no debe cometer con esta carta. |
| `pii[]` | lista | Datos personales de la carta: `category` y `marker`. **Nunca el valor.** Sirve para comprobar que ningún dato llega al LLM. |

Categorías de `pii`: `DNI`, `NIE`, `IBAN`, `EMAIL`, `TELEFONO`, `MATRICULA`, `EXPEDIENTE`, `CSV`, `CP`, `USUARIO`, `CONTRASENA`, `REFERENCIA` (referencias de la carta de pago), `NOMBRE` y `DIRECCION`.

Todas las citas, plazos, fechas e importes deben aparecer literalmente en `corpus/<id>.txt` (comprobación de `verify.quote_in_text`).

### Ejemplo

```yaml
id: caso-x
source: real
synthetic: false
supported: true
document_type: denuncia
verdict:
  action: si
  quote: "plazo de 20 DIAS NATURALES"
options:
  - description: Pagar con reducción del 50 %
    deadline_text: 20 días naturales
    exclusive: true
    quote: "podrá ABONARLA con el 50% de bonificación"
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

Para cada gold, el test comprueba que valida contra el esquema y que existe su texto. También comprueba que el texto pasa `assert_clean`, que sus marcadores coinciden exactamente con `pii` y que todas las citas, plazos, fechas e importes están en el texto.

## Runner de evaluaciones

```bash
uv run python evals/run_evals.py                      # todas las cartas, 3 ejecuciones
uv run python evals/run_evals.py --runs 5             # más ejecuciones por carta
uv run python evals/run_evals.py --model claude-opus-5-5 --model-classify claude-sonnet-5-5
uv run python evals/run_evals.py --rescore evals/results/2026-12-05T1020.json  # sin API
```

Usa la API real del LLM: **cuesta dinero**. Por defecto toma los modelos de `CARTA_CLARA_MODEL_CLASSIFY` / `CARTA_CLARA_MODEL_EXTRACT` (o los de `llm.py`); `--model` cambia el de extracción y `--model-classify` el de clasificación. En los tests se usa `FakeLLMClient` (`tests/test_run_evals.py`).

Cada carta se explica `--runs` veces (por defecto 3): la API no admite temperatura (ADR 007), así que la variabilidad se mide. Escribe `results/<AAAA-MM-DD>T<HHMM>.json` (todas las ejecuciones) y `results/<AAAA-MM-DD>T<HHMM>.md` (resumen para el README), con la hora de inicio de la ronda para que dos rondas del mismo día no se pisen; si ya hay resultados de ese minuto, añade los segundos (`T<HHMMSS>`). La clave del LLM se lee del entorno o de `.env` (sin sobrescribir el entorno), igual que en `scripts/smoke_llm.py`. Cada ejecución guarda la salida del pipeline (clasificación, explicación verificada con sus descartes y traza) junto a sus métricas. Esa salida solo cita el corpus, que ya está anonimizado y versionado. Lo enviado al LLM (prompt y carta anonimizada completa) se guarda solo en memoria para comprobar las fugas y **nunca se escribe**.

**Volver a puntuar sin API.** `--rescore <fichero>.json` recalcula, con el gold y las reglas de comparación actuales, el veredicto, la clasificación y los plazos u obligaciones inventados, no esperados y omitidos de cada ejecución guardada (la carta se vuelve a anonimizar en local), y reescribe ese `.json` y su `.md`. Lo que solo se pudo medir durante la ejecución (fugas, recomprobación de citas, descartes, latencia, tokens y coste) se conserva tal cual. Sirve para corregir el gold o el emparejado sin volver a pagar las llamadas. Con `--note "…"` se añade (o, al repuntuar, se cambia) una nota que aparece bajo el título del resumen.

### Métricas

Reales y sintéticas se agregan por separado.

| Métrica | Cómo se calcula |
|---|---|
| Veredicto correcto | Una carta acierta si el veredicto coincide con el gold en **todas** sus ejecuciones. Se cuentan aparte las cartas con veredicto inestable. |
| Veredicto `no` incorrecto 🔴 | Ejecuciones con `no` cuando el gold no es `no`. Fallo crítico. |
| Plazos u obligaciones inventados 🔴 | Opción mostrada sin pareja en el gold, recurso no opcional sin pareja, recurso opcional en el gold mostrado como obligatorio o plazo que no coincide con el de su pareja, **cuando lo mostrado no está en la carta** (su cita o su plazo no aparecen en el texto anonimizado que recibe el LLM). La verificación de citas lo impide; la métrica vigila que siga siendo así. Fallo crítico. |
| Plazos u obligaciones no esperados 🔴 | Los mismos casos **cuando lo mostrado sí está en la carta**, pero el gold no lo incluye o lo prohíbe: p. ej., en una denuncia, el recurso contencioso-administrativo contra la resolución que llegará después. Fallo crítico. |
| Plazos u obligaciones omitidos | Opciones y recursos del gold sin pareja, y plazos del gold cuya pareja no muestra plazo. Tasa sobre el total de opciones, recursos y plazos del gold. |
| Citas verificadas | Citas mostradas que aparecen literalmente en el texto anonimizado enviado al LLM (lo garantiza `verify.py`; aquí se recomprueba). |
| Clasificación | Soportado / no soportado frente al gold, por ejecución. Además, tipo de documento correcto y matriz de confusión en el JSON. |
| Fugas 🔴 | Ver abajo. Fallo crítico. |
| Datos descartados | Recuento por motivo de la verificación (`cita_no_encontrada`, `valor_fuera_de_cita`, `cifra_fuera_de_cita`, `cifra_fuera_de_carta`, `sin_opciones_verificadas`), sacado de la traza. |
| Latencia y coste | `trace.total_ms` y por paso; tokens de cada llamada × `prices.yaml`. Un modelo sin precio da coste vacío. |

**Emparejado con el gold.** Una opción (o recurso) mostrada se empareja con una del gold del mismo tipo si sus citas comparten una secuencia seguida de palabras de al menos la mitad de la cita más corta (normalizadas como en `verify`); el emparejado es uno a uno, de mayor a menor parecido. Un plazo coincide si, en forma canónica (`verify.canonical`: "VEINTE DIAS" ≡ "20 días"), uno contiene al otro y coincide con el `deadline_text` **o** con el `deadline_date` del gold ("Fecha límite: 23/04/2026" ≡ `23/04/2026`).

**Fugas.** Se comprueba lo que salió hacia el LLM (no las llamadas bloqueadas por `assert_clean`):
- `reglas:<CAT>`: las reglas de anonimización detectan un identificador;
- `marcador_perdido:<marcador>`: un marcador del gold que está en el corpus no llega al LLM;
- `valor:<marcador>`: el valor ficticio de un dato de `pii` aparece en lo enviado (también con espacios, puntos o guiones distintos).

Límite: el corpus real ya está anonimizado y su gold solo guarda marcadores, así que con él la métrica no puede ver un dato real que se escape. La comprobación de valores es la métrica de fugas real y se activa cuando el gold de las cartas sintéticas tenga el campo `value` (issue #14).

### Resumen

El Markdown empieza por los **fallos críticos** (🔴: veredicto `no` incorrecto, plazos u obligaciones inventados o no esperados, fugas), sigue con la tabla de métricas del PRD (reales, sintéticas, objetivo y estado: 🔴 crítico, ⚠️ no cumple, ✅ cumple), otros datos (estabilidad, tipo de documento, descartes, errores, latencia, coste) y una tabla por carta.
