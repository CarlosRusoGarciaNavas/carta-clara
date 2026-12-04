# ADR 007 — Sin temperatura: salida estructurada y `effort`

- Estado: aceptado (2026-12-04)
- Matiza: ADR 002 (el punto "temperatura baja"); el resto de ADR 002 sigue vigente.

## Contexto
ADR 002 pedía llamar al LLM con temperatura baja para reducir la variabilidad. Con los modelos actuales de Claude ya no es posible: Claude Haiku 5.5 y Claude Sonnet 5.5 rechazan valores de `temperature` distintos del de por defecto, y desde la versión de API `2026-10-21` `temperature`, `top_p` y `top_k` dan error en todos los modelos. El SDK actual (`anthropic` 2.x) ni siquiera acepta el parámetro en `messages.parse`.

## Decisión
- No se envía `temperature` ni otros parámetros de muestreo.
- La variabilidad se acota con:
  - **salida estructurada** (`output_format` con el modelo Pydantic): la respuesta solo puede tener la forma del esquema;
  - **`effort` por tarea** (`output_config.effort`): `low` para clasificar y `medium` para extraer. Se ajustará con las evals.
- Las evals miden la estabilidad del veredicto; si varía entre ejecuciones, se revisa el prompt o el `effort`, no el muestreo.

## Alternativas descartadas
- Fijar un modelo antiguo que acepte temperatura: peor calidad y retirada próxima.

## Consecuencias
- (+) El código funciona con los modelos y la versión de API actuales.
- (−) No hay un control directo del muestreo; la estabilidad depende del esquema, del prompt y de las evals.
