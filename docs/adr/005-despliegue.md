# ADR 005 — Contenedor sin estado, sin despliegue público en la v1

- Estado: aceptado (2026-12-03); actualizado (2026-12-07, #18): la v1 se entrega como imagen Docker y no se publica

## Contexto
La v1 debe poder probarse con facilidad, sin almacenar datos y con coste mínimo.

La decisión inicial era publicar la app en un PaaS con plan gratuito o barato y elegir el proveedor en la Fase 6. Al compararlos (2026-12-07), publicar supone dos costes que un proyecto personal no necesita:

- **Servidor:** la app necesita 1 GB de memoria (modelo de spaCy + proceso que lee cada PDF). Render ofrece 512 MB en su plan gratuito, y Hugging Face Spaces ya exige un plan de pago para Docker. La opción preferida, Fly.io con 1 GB, cuesta unos 8 $ al mes siempre encendida.
- **API por visita:** cada carta que envía un visitante se paga en la cuenta de Anthropic del autor. Los límites por IP, por día y de gasto acotan ese coste, pero no lo eliminan.

## Decisión
- Una imagen **Docker** con la app completa; sin base de datos.
- **La v1 no se despliega.** Se ejecuta en local con `docker run` y la clave de API de quien la prueba: cumple "ejecutable con un comando".
- Un solo worker y `--no-proxy-headers`, fijados en el `Dockerfile`: los límites por IP y por día están en la memoria del proceso.
- Se mantiene la protección de coste ya implementada: límite de peticiones por IP y por día, y tamaño máximo de documento.
- El despliegue público pasa a la v2 ([#87](https://github.com/CarlosRusoGarciaNavas/carta-clara/issues/87)), con la comparativa de proveedores y la configuración necesaria.

## Consecuencias
- (+) Sin costes fijos ni gasto de API por visitas de terceros.
- (+) Reproducible: la misma imagen servirá para desplegar en la v2.
- (−) Para probarla hacen falta Docker y una clave de API propia. Quien no los tenga solo verá la demo grabada (#19).
- (−) El comportamiento detrás del proxy de un proveedor queda sin probar en un entorno real.
