# Carta Clara — PRD v1

> Estado: **aprobado** (2026-12-02). Base: `00-descubrimiento.md`. A partir de aquí solo se modifica para **recortar** alcance.

## Problema

Quien recibe una multa de tráfico o su resolución a menudo no entiende si tiene que hacer algo, qué, en qué plazo ni dónde. Las cartas informativas confunden tanto como las que exigen acción: una resolución que **archiva** una multa puede leerse como si hubiera que pagar o recurrir (caso real 02).

## Usuario v1

Ciudadano particular que recibe una **sanción de tráfico** (de un ayuntamiento o de la DGT) en castellano.

## Propuesta de valor

**Explicación verificable**: un veredicto claro ("tienes / no tienes que hacer algo") y cada dato importante acompañado de la **cita literal** de la carta. Si algo no está en la carta, se dice; nunca se inventa.

## Funcionalidad v1

1. **Entrada**: PDF con texto o texto pegado.
2. **Anonimización** antes de llamar al modelo: nombre, DNI/NIE, dirección, matrícula, nº de expediente, códigos de validación y credenciales.
3. **Clasificación** del documento:
   - Soportado: sanción de tráfico → denuncia/incoación, resolución sancionadora, resolución estimatoria/archivo, requerimiento de identificación del conductor.
   - No soportado: cualquier otra carta → "Este tipo de carta aún no está soportado", indicando solo emisor y tipo si se pueden identificar.
4. **Explicación estructurada** (solo para cartas soportadas):
   - **Veredicto** en la primera línea: ¿tengo que hacer algo?
   - Qué es la carta y por qué la he recibido.
   - **Opciones o acciones**, presentadas como elección cuando son excluyentes (pagar con reducción / alegar / identificar al conductor), con su plazo **tal como lo expresa la carta**. Si el plazo de una opción es una sola fecha exacta (`dd/mm/aaaa`) tras una expresión de límite («fecha límite», «hasta el»…), se añaden los días que quedan y «Añadir al calendario», calculados en el navegador (ADR 009).
   - Importe y puntos, si constan.
   - Dónde y cómo hacerlo.
   - Recursos disponibles, marcados como **opcionales** cuando la resolución es favorable.
   - "La carta no indica…" cuando falta un dato relevante.
5. **Citas verificadas**: cada plazo, importe, obligación y recurso lleva una cita literal que se **comprueba por código** contra el texto original. Si la cita no aparece, el dato no se muestra.
6. **Avisos**: "No es asesoramiento legal" y "no se guarda tu carta".
7. **Sin persistencia**: no se almacena el documento ni la respuesta.

## Evaluación (parte del entregable)

- **Corpus**: ≥ 20 cartas de tráfico anotadas a mano + ≥ 5 cartas no soportadas. Fuentes: reales propias, modelos públicos, Tablón Edictal Único y sintéticas (reportadas por separado).
- **Métricas** (publicadas en el README):
  | Métrica | Objetivo v1 |
  |---|---|
  | Veredicto de acción correcto (sí/no) | 100 % |
  | Plazos u obligaciones inventados | 0 |
  | Plazos u obligaciones omitidos | ≤ 5 % |
  | Citas que existen literalmente en el texto | 100 % (garantizado por código) |
  | Clasificación soportado / no soportado | ≥ 95 % |
  | Datos personales enviados al modelo (fugas) | 0 |
- Casos críticos obligatorios: `corpus/casos-01-02.md` (multa con cuatro opciones; resolución de archivo con plazos de recurso que **no** son tareas).

## Fuera de alcance (v1)

- Foto u OCR de documentos escaneados → v2.
- Cálculo del final de los plazos relativos (días naturales/hábiles, festivos) → v2 (#94). Las fechas exactas que da la carta sí tienen cuenta atrás (ADR 009).
- Valenciano y otros idiomas → v2.
- Otras categorías (Hacienda, Seguridad Social, IBI, otras sanciones municipales, juzgados…) → v2, una por una.
- Redactar alegaciones, recursos o identificaciones del conductor.
- Cuentas de usuario, historial, recordatorios de plazos en el servidor. El `.ics` del ADR 009 se genera en el navegador y no deja nada guardado.
- App móvil nativa.

## Demo y criterio de terminado

- GIF/vídeo con tres cartas: caso 01 (hay que decidir), caso 02 ("no tienes que hacer nada") y una carta no soportada.
- Métricas de evaluación publicadas en el README.
- Resto: Definición de terminado del [método de trabajo](metodo-de-trabajo.md#definición-de-terminado-v1).

## Riesgos

| Riesgo | Mitigación |
|---|---|
| Decir "no tienes que hacer nada" cuando sí hay que actuar | Veredicto evaluado al 100 %; ante duda, el veredicto es "revisa: puede haber algo que hacer" |
| Inventar plazos o recursos | Citas verificadas por código; regla "si no hay cita, no se muestra" |
| Filtrar datos personales | Anonimización previa + métrica de fugas |
| Que el usuario lo tome como consejo legal | Aviso visible + recomendación de consultar con el órgano emisor |
