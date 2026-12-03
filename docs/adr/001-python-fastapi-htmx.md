# ADR 001 — Python + FastAPI + HTMX

- Estado: aceptado (2026-12-03)

## Contexto
El núcleo del producto es un pipeline de IA (anonimización, LLM, verificación) y una batería de evaluaciones. La interfaz es una sola página. El autor domina Java/Spring Boot y Angular, pero el objetivo del portfolio es AI Engineering.

## Opciones
1. **Python + FastAPI + Jinja/HTMX**: ecosistema de IA más completo (Presidio, spaCy, Pydantic, SDKs, herramientas de evals). Un solo lenguaje y un solo despliegue.
2. **Java + Spring Boot (Spring AI) + Angular**: stack conocido; anonimización en español y herramientas de evaluación menos maduras; dos proyectos que desplegar.
3. **TypeScript (Next.js + AI SDK)**: un lenguaje para todo y despliegue sencillo; NER/anonimización en español mucho más limitada.

## Decisión
Opción 1. Frontend con plantillas + HTMX para no invertir tiempo en una SPA: el valor del proyecto está en el pipeline y las evals.

## Consecuencias
- (+) Stack estándar en AI Engineering; mejores librerías para cada paso.
- (+) Un contenedor, un despliegue.
- (−) Curva de aprendizaje de Python/FastAPI para el autor (aceptada: también es aprendizaje para el portfolio).
- (−) Interfaz sencilla; si en v2 hace falta más interactividad, se reevalúa.
