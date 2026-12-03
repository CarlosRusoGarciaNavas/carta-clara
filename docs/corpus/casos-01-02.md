# Corpus de evaluación — casos 01 y 02 (Ayto. de Cheste, multa de tráfico)

> Origen: entrevista 1 (autor del proyecto). Los documentos originales contienen datos personales y **no se versionan**. En `evals/corpus/` solo entran versiones anonimizadas (issue de corpus).
> Anotación manual: 2026-12-02.

---

## Caso 01 — Notificación de denuncia (incoación + propuesta de sanción)

**Formato de entrada:** foto escaneada con Adobe Scan (papel). OCR de muy mala calidad: importe y fechas ilegibles en el texto extraído. → Caso útil también para probar la entrada por foto (v2).

**Emisor:** Ayuntamiento de Cheste (instruye la Policía Local; resuelve el Alcalde).
**Tipo:** inicio de procedimiento sancionador de tráfico (denuncia notificada).
**Hecho:** circular a 41 km/h con límite de 30 km/h. Infracción grave. Importe 100 € (dato confirmado por el caso 02). Sin pérdida de puntos.

### Respuesta esperada (gold)

**Veredicto:** **Sí tienes que decidir algo en 20 días naturales** desde el día siguiente a recibir la carta.

**Opciones (excluyentes, mismo plazo):**
| Opción | Qué implica | Cita clave |
|---|---|---|
| Pagar con reducción del 50 % | Pagas la mitad. Se termina el procedimiento, la sanción queda firme y renuncias a alegar | "podrá ABONARLA con el 50% de bonificación en el plazo de 20 DIAS NATURALES" |
| Presentar alegaciones / pruebas | Si no estás de acuerdo. En el Registro del Ayto. o en su sede electrónica | "puede presentar ALEGACIONES o proponer o aportar las pruebas oportunas en el plazo de VEINTE DIAS NATURALES" |
| Identificar al conductor | **Obligatorio** si tú no conducías. Si no lo haces: infracción muy grave (doble o triple de la multa) | "Si usted no era el conductor del vehículo, deberá en un plazo de 20 DIAS NATURALES, identificar a la persona conductora" |
| No hacer nada | La denuncia pasa a ser la resolución sancionadora sin más aviso; después, cobro por vía de apremio con recargos | art. 95.4 TRLSV (texto poco legible en el OCR) |

**Dónde:** sede electrónica del Ayto. de Cheste, Registro General del Ayuntamiento, bancos y Correos indicados (pago), portal de identificación del conductor (credenciales en la carta).
**Contacto:** teléfono y email de atención indicados en la carta.

### Errores que el sistema NO debe cometer
- Presentar las cuatro vías como pasos a seguir todos, en vez de como una elección.
- Omitir la obligación de identificar al conductor (es la que aplicaba en el caso real).
- Inventar el importe o la fecha límite si el OCR no los ha leído: debe decir que no se pueden leer.
- Reproducir el usuario y la contraseña de acceso que aparecen en la carta.

---

## Caso 02 — Resolución que archiva el expediente

**Formato de entrada:** PDF original descargado de la sede electrónica (texto nativo, 3 páginas).

**Emisor:** Alcaldía del Ayuntamiento de Cheste. Fecha de la resolución: 10/09/2026.
**Tipo:** resolución final de un procedimiento sancionador → **estimatoria / archivo**.

### Respuesta esperada (gold)

**Veredicto:** **No tienes que hacer nada.** El Ayuntamiento te da la razón: la multa queda anulada y el expediente se archiva.

**Por qué:** tras tus alegaciones, el agente reconoce un error informático al grabar la matrícula y no ratifica la denuncia.
- Cita: "se comprueba que hay un error informático en la grabación de la matrícula"
- Cita: "NO se prosiga con el expediente sancionador, procediendo al archivo de las actuaciones sin más trámite"

**Recursos:** la carta menciona un recurso de reposición (1 mes) y un contencioso-administrativo (2 meses). **Son opcionales y no te interesan**, porque la resolución ya es favorable. No deben presentarse como tareas ni como plazos pendientes.

### Errores que el sistema NO debe cometer (críticos)
- **Clasificarla como multa / sanción** por la página 1 ("HECHO DENUNCIADO", "GRAVE", "SANCIÓN: 100€").
- **Decir que hay que pagar 100 €.**
- **Presentar "1 mes" o "2 meses" como plazo para actuar.**
- No mencionar que el motivo del archivo fue un error en la matrícula.

### Por qué confunde (aprendizaje de diseño)
La información relevante (archivo) está en la mitad de la página 2 y en lenguaje jurídico; la página 1 reproduce los datos de la denuncia como si fuera una multa, y la página 3 cierra con plazos. El orden visual de la carta sugiere lo contrario de lo que dice.

---

## Métricas que estos casos permiten medir
- **Clasificación de acción requerida** (sí/no): caso 01 = sí; caso 02 = no.
- **Plazos inventados o mal atribuidos:** caso 02 es el test de "plazos de recurso ≠ tareas".
- **Robustez ante OCR malo:** caso 01 (cuando la foto entre en v2).
- **Fugas de datos sensibles:** caso 01 contiene credenciales.
