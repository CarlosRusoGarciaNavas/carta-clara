# ADR 002 — LLM: Claude con salida estructurada, dos modelos

- Estado: aceptado (2026-12-03)

## Contexto
Hay dos tareas de LLM con exigencias distintas: clasificar el documento (simple, frecuente) y extraer la explicación estructurada con citas (exigente). La salida debe ser JSON validable.

## Decisión
- Proveedor: **Claude (API de Anthropic)**, con salida estructurada (esquema JSON / tool use) validada con Pydantic.
- **Modelo pequeño** para clasificar y **modelo intermedio** para extraer.
- Llamadas detrás de una interfaz propia (`LLMClient`) para poder cambiar de modelo o proveedor y comparar en las evals.
- Temperatura baja (matizado por ADR 007: los modelos actuales no la aceptan; se usa `effort`); prompts versionados en `src/carta_clara/prompts/`.

## Alternativas descartadas
- Un solo modelo grande para todo: más caro y lento para la clasificación.
- Modelo local (open source): sin coste por llamada, pero peor calidad en español jurídico y despliegue mucho más pesado. Posible comparación en v2.

## Consecuencias
- (+) Coste controlado y calidad alta en la tarea crítica.
- (+) La interfaz permite publicar una comparativa entre modelos en el README.
- (−) El texto (ya anonimizado) sale a un servicio externo → se declara en el producto.
- (−) Dependencia de una API de pago → límites de gasto (ver arquitectura).
