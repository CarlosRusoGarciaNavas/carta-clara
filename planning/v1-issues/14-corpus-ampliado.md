# Ampliar el corpus: ≥ 20 cartas de tráfico y ≥ 5 no soportadas
Labels: evals
---
## Objetivo
Llegar al tamaño de corpus del PRD sin depender de terceros.

## Tareas
- Modelos públicos de administraciones (p. ej. multa de Madrid), anuncios del Tablón Edictal Único (BOE) y cartas sintéticas generadas a partir de las reales (`synthetic: true`).
- Cubrir los 4 tipos soportados, con varios emisores (ayuntamientos distintos y DGT).
- ≥ 5 cartas no soportadas (Hacienda, IBI, otra sanción municipal…).
- Anotar el gold de cada una a mano.

## Criterios de aceptación
- [ ] ≥ 20 cartas de tráfico y ≥ 5 no soportadas con gold válido.
- [ ] Ningún dato personal real.
- [ ] Origen documentado por carta.

## Depende de
#12
