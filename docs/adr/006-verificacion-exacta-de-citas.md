# ADR 006 — Verificación exacta de citas (sin coincidencia aproximada)

- Estado: aceptado (2026-12-03)
- Sustituye parcialmente a: ADR 004 (la parte de coincidencia aproximada con `rapidfuzz`)

## Contexto
La ADR 004 preveía, si la búsqueda exacta fallaba, una coincidencia aproximada con `rapidfuzz` y un umbral muy alto, pensada para tolerar espacios, saltos de línea y guiones. Pero una diferencia de uno o dos caracteres puede cambiar el significado de la cita y aun así superar un umbral alto:

- "20 días" → "30 días" (otro plazo).
- "100 €" → "1000 €" (otro importe).
- "NO se prosiga" → "se prosiga" (la negación desaparece y la resolución favorable parece una sanción).

Son justo los errores críticos de `docs/corpus/casos-01-02.md`. Aceptar una cita así rompería la garantía de que "citas verificadas = 100 %".

## Decisión
- **Solo coincidencia exacta**, después de normalizar con la misma función la carta (anonimizada) y la cita:
  - Unicode NFKC.
  - Comillas y guiones tipográficos unificados («», “”, ‘’ → `"` y `'`; –, —, ‐, − → `-`).
  - Las palabras partidas con guion a final de línea se unen, y los guiones entre letras se eliminan ("contencioso-administrativo" coincide aunque el salto de línea caiga en el guion).
  - Espacios y saltos de línea colapsados en un solo espacio.
  - Sin distinguir mayúsculas ni tildes.
- La coincidencia tiene que empezar y terminar en límite de palabra: "100" no se valida dentro de "1000".
- La coincidencia no puede ir justo detrás de una negación ("no", "ni", "nunca", "jamás", "tampoco"). Si no, una cita que quita el "NO" inicial sería una subcadena exacta de la carta.
- **El valor mostrado tiene que salir de su propia cita.** `amount.value`, `points.value`, `options[].deadline_text` y `appeals[].deadline_text` (cuando no son nulos) deben aparecer dentro de su cita, con la misma normalización y límite de palabra. Si no, el elemento se descarta con el motivo `valor_fuera_de_cita`, distinto de `cita_no_encontrada`. Así, "1000 €" con la cita "SANCIÓN: 100 €" no se muestra.
- Se elimina `rapidfuzz` y el umbral configurable.
- El resto de la ADR 004 sigue vigente: cada dato lleva su cita; un dato sin cita verificada se descarta y queda en la traza (`dropped_items`); si cae la cita del veredicto, el veredicto pasa a `revisar`.

## Límites
- **Existencia, no interpretación.** La verificación garantiza que el texto citado existe en la carta y que el valor mostrado sale de esa cita. No garantiza que el dato esté bien interpretado: una cita real puede ir unida a una descripción, una opción o un veredicto equivocados.
- **El filtro de negaciones es parcial.** Solo rechaza una coincidencia que va justo detrás de una palabra de negación. No detecta una cita que empieza más adelante: con "NO se prosiga con el expediente…" en la carta, la cita "prosiga con el expediente…" se valida.
- **La corrección del veredicto se garantiza con las evals.** El código asegura que la cita del veredicto existe; que `si` / `no` / `revisar` sea correcto se mide con el corpus de evaluación y su métrica de veredicto correcto.

## Consecuencias
- (+) Una cita con un número, importe o negación distinto de la carta nunca se valida.
- (+) Una dependencia menos y ningún umbral que ajustar.
- (−) Las citas con errores menores de transcripción (una letra cambiada, OCR defectuoso) se descartan. Se ve en la métrica de omisiones de las evals; si resulta relevante, se puede ampliar la normalización, nunca con coincidencia aproximada.
