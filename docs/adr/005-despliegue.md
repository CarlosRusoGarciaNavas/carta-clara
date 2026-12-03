# ADR 005 — Despliegue en un contenedor sin estado

- Estado: aceptado (2026-12-03); proveedor concreto pendiente de elegir en la Fase 6 (issue de despliegue)

## Contexto
La v1 debe estar accesible públicamente para la demo, sin almacenar datos y con coste mínimo.

## Decisión
- Una imagen **Docker** con la app completa; sin base de datos.
- Desplegar en un PaaS con plan gratuito o barato que acepte contenedores (candidatos: Render, Fly.io, Railway, Hugging Face Spaces). Se decide en la Fase 6 comparando precio y memoria disponible (el modelo de spaCy necesita RAM).
- Protección de coste: límite de peticiones por IP, tamaño máximo de documento y límite de gasto en la cuenta del proveedor del LLM.

## Consecuencias
- (+) Reproducible en local con `docker run`, lo que también cumple "ejecutable con un comando".
- (−) Los planes gratuitos pueden dormir la app → primera petición lenta (aceptable para una demo).
