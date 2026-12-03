# Interfaz web: subir o pegar la carta y ver la explicación
Labels: web
---
## Objetivo
Página única con FastAPI + Jinja + HTMX (ADR 001).

## Tareas
- Formulario: subir PDF o pegar texto.
- Resultado en orden fijo: veredicto destacado → qué es → opciones con plazo y cita → importe/puntos → dónde → recursos (opcionales marcados) → "la carta no indica…".
- Vista para "no soportado" y para cada error tipado (PDF escaneado, demasiado grande…).
- Avisos siempre visibles: "No es asesoramiento legal" y "No guardamos tu carta; los datos personales se eliminan antes de procesarla".
- Accesible y usable en móvil.

## Criterios de aceptación
- [ ] Tests de la API con `FakeLLMClient` (respuesta soportada, no soportada y error).
- [ ] Revisión manual en móvil y escritorio con los casos 01 y 02.

## Depende de
#11
