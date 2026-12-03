# Protección de coste y privacidad en producción
Labels: web, privacidad
---
## Objetivo
Que la demo pública no se pueda abusar ni filtre datos.

## Tareas
- Límite de peticiones por IP.
- Límites de tamaño y páginas aplicados en la API.
- Logs estructurados sin contenido de cartas (solo traza del pipeline).
- Cabeceras de seguridad básicas.
- Documentar el límite de gasto a configurar en la cuenta del proveedor del LLM.

## Criterios de aceptación
- [ ] Test que supera el límite por IP y recibe 429.
- [ ] Test que comprueba que los logs de una petición no contienen texto de la carta.

## Depende de
#16
