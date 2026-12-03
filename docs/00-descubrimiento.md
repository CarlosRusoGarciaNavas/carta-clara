# Fase 1 — Descubrimiento: Carta Clara

> Estado: **cerrada** (2026-12-02). Validación directa limitada a 1 caso (ver sección 8, limitaciones). Las entrevistas adicionales pasan a ser **no bloqueantes**: si llegan, se añaden a la sección 6.

## 1. Problema

Un ciudadano recibe una comunicación administrativa (multa, requerimiento, resolución, notificación) y no entiende qué es, qué tiene que hacer, en qué plazo, dónde ni qué derechos tiene. Consecuencias: trámites incompletos, plazos perdidos, recargos y dependencia de la atención presencial o de un gestor.

## 2. Para quién (hipótesis, a validar)

| Segmento | Por qué le duele | Notas |
|---|---|---|
| Ciudadano medio con multa o carta de Hacienda | Miedo a sanción, jerga jurídica | Segmento más amplio |
| Autónomos | Reciben muchas comunicaciones de Hacienda | Encuesta de Declarando: ~7 de cada 10 dicen no entenderlas |
| Personas mayores | Menos autonomía digital y lectora | Suelen delegar en familiares |
| Extranjeros residentes (muy presentes en la provincia de Alicante) | Barrera de idioma + jerga | Muchas apps internacionales se centran aquí |

## 3. Evidencia de que el problema es real

- **Ayuntamiento de Alicante, Compra Pública de Innovación 2025, Reto 2 "Lenguaje claro y comunicación accesible"**: la propia administración reconoce el problema. En la consulta preliminar participaron 19 entidades y se recibieron 27 propuestas (jornada de resultados, julio 2026). Lo que buscan es una herramienta **para el personal municipal**, con control de equivalencia jurídica y evaluación automática de legibilidad.
- **AEAT (2023)**: rediseñó sus cartas más habituales y añadió un resumen en primera página (qué recibes, por qué, qué debes hacer).
- **Ayuntamiento de Madrid**: proyecto "Comunicación Clara", nuevo modelo de multa de tráfico más visual y sencillo.
- **Declarando (encuesta a autónomos)**: cerca de 7 de cada 10 no entienden las notificaciones de Hacienda; ~10 % ha sufrido una sanción por ello.
- **Bitkom (Alemania, nov 2026)**: entre quienes usan IA para tratar con la administración, una cuarta parte la usa para que le expliquen cartas. Indica que el comportamiento ya existe (con herramientas genéricas).

## 4. Panorama de soluciones

### 4.1 Lado administración (quien redacta)

| Solución | Qué hace | Relación con este proyecto |
|---|---|---|
| ClearText (CENID / UA, Alicante) | Adaptación automática a lectura fácil (norma UNE), orientada a administraciones | Distinto usuario; referencia técnica y posible contacto local |
| ArText claro (UNED) | Ayuda a redactar textos jurídico-administrativos claros, en castellano y catalán | Distinto usuario |
| CPI Alicante Reto 2 | Futura herramienta para personal municipal | Valida el problema; no compite con el lado ciudadano |
| Rediseños AEAT / Madrid | Cartas mejor escritas en origen | Reducen el problema solo en esos emisores |
| SUMM AI (Alemania) | Traductor a lenguaje sencillo, B2B/administración | Referencia internacional |

### 4.2 Lado ciudadano (quien recibe)

| Solución | Ámbito | Qué hace | Observaciones |
|---|---|---|---|
| ChatGPT / Gemini / Claude | Global | El usuario pega la carta y pregunta | **Competidor real nº 1**: gratis, ya en el móvil. Sin estructura fija, sin garantías de fidelidad, datos personales enviados tal cual |
| Luz (TaxDown) | España, solo Hacienda | IA + asesores humanos ante cartas de Hacienda | Comercial, vertical fiscal |
| asesor.legal | España | Asistente IA de despacho para cartas de Hacienda/sanciones | Embudo hacia abogados |
| DGT "María" | España, tráfico | Asistente para trámites DGT | No explica cartas concretas |
| Totoy | Austria / UE | Foto del documento → explicación en lenguaje sencillo en 18 idiomas | Muy cercano a la idea |
| mika "Behördenbrief-Übersetzer" | Alemania | Explica cartas, pasos y plazos | Muy cercano |
| BriefAI, xPlainly, DocCheck, ExplainThisDoc, Nkemba… | Global (EE. UU., UK) | Foto → qué significa, qué hacer, para cuándo; algunas redactan respuesta | Muchas apps pequeñas y recientes |
| "Explicame: Understand Letters" | EE. UU. (inglés/español) | Igual concepto | Su nombre coincidía con el provisional del proyecto → se renombró a **Carta Clara** |

### 4.3 Revisión de la hipótesis del hueco

> Hipótesis inicial: "falta algo orientado a quien recibe la carta".

**Resultado: refutada a nivel global, parcialmente cierta en España.** Hay muchas apps para quien recibe, pero:
- Son genéricas (cualquier carta, cualquier país) y no conocen el procedimiento administrativo español (plazos en días hábiles, recursos de alzada/reposición, pago voluntario con reducción, órgano competente…).
- Ninguna de las revisadas publica cómo mide que **no inventa ni pierde** plazos u obligaciones.
- En España, lo vertical que existe es comercial (Hacienda) o del propio emisor (DGT).
- Ninguna contempla el valenciano.

## 5. Posicionamiento propuesto

No competir por "explicar cartas" (ya existe), sino por **explicación verificable para cartas administrativas españolas**:

1. **Trazabilidad**: cada plazo, importe, obligación y recurso extraído va acompañado de la **cita literal** del texto original. Si no hay cita, no se muestra.
2. **No inventar**: si la carta no indica un plazo o un recurso, se dice explícitamente ("la carta no indica…") en lugar de rellenar con conocimiento general.
3. **Evals publicadas**: conjunto de cartas anotadas a mano y métricas de fidelidad (plazos/obligaciones perdidos o inventados) y legibilidad, publicadas en el README.
4. **Privacidad**: anonimización de datos personales (nombre, DNI, dirección, matrícula) antes de enviar el texto al modelo; no se guarda nada.

Para un portfolio de AI Engineering, este enfoque es más valioso que la novedad de la idea: muestra extracción estructurada, *grounding*, evaluación y gestión de datos sensibles.

## 6. Validación con usuarios

Objetivo inicial: 3–5 conversaciones. **Decisión (2026-12-02): no bloqueante.** Se cierra la fase con 1 caso; las respuestas que lleguen después se añaden aquí.

### Guion

1. Cuéntame la última carta oficial que recibiste y no entendiste del todo. ¿De quién era?
2. ¿Qué hiciste para entenderla? (buscar en Google, preguntar a alguien, ChatGPT, gestor, ir en persona…)
3. ¿Cuánto tiempo o dinero te costó resolverlo?
4. ¿Alguna vez se te ha pasado un plazo o has pagado un recargo por no entender una carta?
5. Si has usado ChatGPT u otra IA para esto: ¿te fiaste de la respuesta? ¿Lo comprobaste?
6. ¿Te importaría pegar una carta con tus datos en una app? ¿Y si se anonimizan antes?
7. ¿Me podrías pasar una carta (tachando tus datos) para mis pruebas? → **alimenta el corpus de evals**

### Resultados

| # | Perfil | Tipo de carta | Cómo lo resolvió | ¿Plazo perdido / recargo? | ¿Usó IA? | Cita textual relevante |
|---|---|---|---|---|---|---|
| 1 | Carlos, desarrollador (Alicante) | Multa municipal errónea (Ayto. de Cheste) + resolución posterior que archiva el expediente | La releyó varias veces, solo; le llevó "un rato" | No, pero **llegó a creer que tenía que volver a pagar o recurrir** tras recibir la resolución favorable | No | "Me confundía la manera en la que estaba escrita la carta" |

**Notas entrevista 1:**
- Confirma el fallo más grave a evitar: una carta que **no** exige acción se interpreta como si la exigiera (y al revés sería aún peor).
- La confusión venía de la redacción en general → el veredicto inicial ("tienes / no tienes que hacer algo") aporta más que simplificar frase a frase.
- El análisis de la resolución (corpus, caso 02) explica la confusión: la página 1 reproduce los datos de la multa (hecho, "GRAVE", "SANCIÓN: 100€"), el archivo aparece a mitad de la página 2 en lenguaje jurídico y la página 3 termina con plazos de recurso que no le afectan.
- Pregunta 6 (privacidad): sin respuesta personal clara; considera que depende de cada persona.
- Cartas aportadas: multa (foto, Adobe Scan) y resolución (PDF de sede electrónica) → `corpus/casos-01-02.md`.

## 7. Preguntas que pasan a la Fase 2 (alcance v1)

> Resueltas en `01-prd.md` (aprobado el 2026-12-02).

- **Categoría inicial**: sanciones de tráfico (municipales y DGT); el resto de cartas se clasifican como "no soportadas".
- **Entrada**: PDF con texto o texto pegado. El caso 01 muestra que el OCR clásico sobre una foto da un texto casi ilegible → foto en v2.
- **Cálculo de fecha límite**: se muestra el plazo tal como lo dice la carta; el cálculo de la fecha, en v2.
- **Idioma**: castellano en v1; valenciano en v2.
- **Nombre**: **Carta Clara** (el provisional coincidía con una app existente).
- **Corpus**: ver plan en la sección 8.

## 8. Conclusión

**¿Se confirma el problema?** Sí, principalmente por **evidencia secundaria** sólida (la propia administración lo reconoce y lanza proyectos para resolverlo; encuestas de Declarando y Bitkom) y por **un caso propio** documentado con las cartas reales.

**¿Se sigue adelante con el posicionamiento?** Sí. La sección 5 ("explicación verificable": citas literales, no inventar, evals publicadas, privacidad) se mantiene. El caso 02 confirma su valor: un modelo que "extrae plazos" sin entender el tipo de documento presentaría los plazos de recurso de una resolución favorable como tareas pendientes.

**Propuesta de alcance para la Fase 2:** empezar por **multas de tráfico y sus resoluciones**, para un ciudadano particular. Motivos:
- Hay corpus real ya anotado (casos 01 y 02), con un caso que exige acción y otro que no.
- Procedimiento acotado y bastante homogéneo (TRLSV: 20 días naturales, pago con reducción del 50 %, alegaciones, identificación del conductor, archivo/sanción).
- Hay modelos públicos (p. ej. la multa de Madrid) y anuncios publicados en el Tablón Edictal Único del BOE.

**Plan de corpus sin depender de terceros:**
1. Casos reales propios (01, 02).
2. Modelos y ejemplos publicados por administraciones (Madrid, AEAT, otros ayuntamientos).
3. Anuncios de notificación de multas del Tablón Edictal Único (texto administrativo real, aunque resumido).
4. Cartas **sintéticas** generadas a partir de las reales, marcadas como sintéticas y con métricas reportadas por separado.
5. Cartas de terceros, si llegan (no bloqueante).

**Limitaciones de esta fase (a declarar en el README):**
- Validación directa con un solo usuario, que además es el autor del proyecto → riesgo de sesgo.
- Segmentos (autónomos, mayores, extranjeros) no contrastados directamente; se apoyan en fuentes secundarias.
- La disposición a compartir cartas con datos personales no está validada.

## Fuentes

- Ayuntamiento de Alicante, Reto 2 (ficha): https://www.alicante.es/sites/default/files/documentos/202512/reto-2-lenguaje-claro-y-comunicacion-accesible.pdf
- Ayuntamiento de Alicante, informe de vigilancia tecnológica: https://www.alicante.es/sites/default/files/documentos/202512/reto-2-lenguaje-claro-informe-vigilancia-tecnologica.pdf
- Ayuntamiento de Alicante, 27 propuestas de IA (jul 2026): https://www.alicante.es/es/node/49211
- Presentación de resultados CPM (jul 2026): https://www.alicante.es/sites/default/files/documentos/202607/presentacion-pptx-resultados-cpm-alicante-08-07-26.pdf
- AEAT, simplificación de documentos (2023): https://www.lamoncloa.gob.es/serviciosdeprensa/notasprensa/hacienda/Paginas/2023/021123-aeat-eliminacion-barreras-comprension.aspx
- Madrid, nueva multa clara: https://www.madrid.es/UnidadesDescentralizadas/Calidad/LenguajeClaro/ficheros/NotaPrensa_multa911.pdf
- Declarando, autónomos y notificaciones: https://declarando.es/?p=33439
- Bitkom, IA y cartas de la administración (nov 2026): https://www.bitkom.org/print/pdf/node/28629
- ClearText: https://alicanteplaza.es/alicanteplaza/cleartext-herramienta-simple-text
- ArText claro: https://telos.fundaciontelefonica.com/?pdf=26500
- TaxDown (Luz): https://taxdown.es/?page_id=16707
- DGT, asistente María: https://www.dgt.es/comunicacion/notas-de-prensa/20251906-nueva-asistente-virtual-dgt-ayuda-a-ciudadanos-tramites
- Totoy: https://www.derstandard.at/story/3000000187573/app-wien-uebersetzung-behoerden-deutsch
- mika: https://www.ingenieur.de/technik/fachbereiche/kuenstliche-intelligenz/amtsdeutsch-entziffern-so-hilft-ki-bei-behoerdenbriefen/
- BriefAI: https://apps.apple.com/us/app/-/id6757674090
- Explicame: Understand Letters: https://apps.apple.com/us/app/-/id6760152819
- SUMM AI: https://www.eib.org/en/stories/language-simplifier-software-summai
