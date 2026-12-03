# Definir los esquemas de datos del pipeline (Pydantic)
Labels: pipeline
---
## Objetivo
Modelos tipados para la entrada y salida de cada paso, según `docs/02-arquitectura.md`.

## Tareas
- `schemas.py` con: `Document` (texto normalizado + metadatos), `AnonymizedDocument`, `Classification` (`supported`, `document_type`, `issuer`, `confidence`), `Explanation` (veredicto, qué es, opciones, importe, puntos, dónde, recursos, no indicado) y los tipos auxiliares (`Quote`, `Option`, `Appeal`…).
- Enums para `verdict.action` (`si` / `no` / `revisar`) y `document_type`.
- Cada dato que lo requiera lleva un campo `quote`.
- Método para exportar el JSON Schema de `Explanation` (lo usará el LLM).

## Criterios de aceptación
- [ ] Tests que validan un JSON correcto y rechazan uno sin `quote` o con un veredicto inválido.
- [ ] El JSON Schema exportado se genera sin errores.

## Depende de
#1
