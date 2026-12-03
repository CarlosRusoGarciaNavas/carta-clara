# Ingesta: texto pegado y PDF con capa de texto
Labels: pipeline
---
## Objetivo
Convertir la entrada del usuario en texto normalizado.

## Tareas
- `ingest.py`: `from_text(str)` y `from_pdf(bytes)` con `pdfplumber`.
- Normalización: espacios, saltos de línea, guiones de fin de línea, encabezados/pies repetidos si es sencillo.
- PDF sin capa de texto → error tipado `ScannedPdfNotSupported`.
- Límites configurables: tamaño máximo del fichero y nº máximo de páginas → errores tipados.

## Criterios de aceptación
- [ ] Tests con un PDF de texto, un PDF escaneado (imagen) y un PDF demasiado grande (fixtures sin datos personales).
- [ ] La normalización es determinista y tiene tests de casos de borde (guion de fin de línea, espacios múltiples).

## Depende de
#3
