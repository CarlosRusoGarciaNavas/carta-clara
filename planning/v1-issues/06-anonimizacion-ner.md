# Anonimización (2/2): nombres y direcciones con Presidio + spaCy
Labels: pipeline, privacidad
---
## Objetivo
Detectar nombres de persona y direcciones libres que las regex no cubren.

## Tareas
- Integrar Presidio con el modelo de spaCy en español (elegir tamaño `md`/`lg` midiendo memoria y calidad; documentar la elección).
- Combinar con las reglas de #5 en una función única `anonymize(document) -> AnonymizedDocument`.
- Lista de excepciones para entidades públicas (nombres de organismos, "Alcalde", "Policía Local"…).

## Criterios de aceptación
- [ ] Tests con nombres y direcciones de ejemplo (inventados) en distintas posiciones de la carta.
- [ ] El nombre del organismo emisor no se anonimiza.
- [ ] Tiempo de anonimización medido y anotado en la PR.

## Depende de
#5
