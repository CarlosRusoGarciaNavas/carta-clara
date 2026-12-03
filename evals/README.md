# Evals — corpus y respuestas esperadas (gold)

```
evals/
├── corpus/   # cartas anonimizadas, una por fichero: <id>.txt
├── gold/     # respuesta esperada anotada a mano: <id>.yaml
└── results/  # resultados de run_evals.py (issue #13)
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
