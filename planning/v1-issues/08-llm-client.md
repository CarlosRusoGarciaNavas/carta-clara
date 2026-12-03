# Cliente LLM: interfaz propia, implementación con Claude y cliente falso
Labels: pipeline, ia
---
## Objetivo
Aislar el proveedor del LLM detrás de una interfaz (ADR 002).

## Tareas
- `LLMClient` (protocolo) con un método para pedir salida estructurada a partir de un prompt, un texto y un modelo Pydantic.
- `AnthropicClient`: SDK oficial, salida estructurada, temperatura baja, reintentos y timeout; modelos configurables por variable de entorno (uno pequeño para clasificar, uno intermedio para extraer).
- `FakeLLMClient` para tests (respuestas fijas por caso).
- `AnthropicClient` llama a `assert_clean` antes de enviar nada.
- Registro de uso (tokens, latencia) sin contenido.

## Criterios de aceptación
- [ ] Tests con `FakeLLMClient`; ningún test llama a la API real.
- [ ] Test que comprueba que `AnthropicClient` rechaza texto con un DNI sin hacer la llamada.
- [ ] Un script manual (`scripts/smoke_llm.py`) prueba la API real con un texto inventado.

## Depende de
#3, #5
