# Carta Clara — Arquitectura v1

> Estado: **aprobada** (2026-12-03). Base: `01-prd.md` (aprobado). Decisiones en `adr/`.

## Visión general

Una sola aplicación web (un contenedor) con un pipeline de 5 pasos. El LLM solo interviene en 2 de ellos; todo lo que se puede garantizar por código se hace por código.

```
PDF / texto
   │
   ▼
1. Ingesta ──────────────► texto normalizado            (código)
   │
   ▼
2. Anonimización ────────► texto con [NOMBRE_1], [DNI_1]…  (código, local)
   │                       └─ control: si queda un DNI/matrícula → abortar
   ▼
3. Clasificación ────────► soportado / no soportado + tipo  (LLM pequeño)
   │        └─ no soportado → respuesta "aún no soportado"
   ▼
4. Extracción estructurada ► JSON validado con Pydantic    (LLM)
   │
   ▼
5. Verificación de citas ─► se eliminan datos sin cita real (código)
   │                       └─ si cae la evidencia del veredicto → "revisa"
   ▼
Presentación: veredicto primero, después el detalle con citas
```

## Pasos

### 1. Ingesta
- PDF → texto con `pdfplumber`. Si el PDF no tiene capa de texto (escaneado) → mensaje "PDF escaneado no soportado en v1".
- Se descarta el texto vertical o girado (bandas del margen con el CSV o la firma electrónica): `pdfplumber` lo extrae invertido y la anonimización no podría reconocerlo.
- Texto pegado → directo.
- Normalización: espacios, saltos de línea, guiones de fin de línea. Se guarda el texto normalizado **anonimizado** como referencia para verificar citas.
- Límites (control de coste, `IngestLimits`): PDF de hasta 5 MB y 10 páginas, y hasta 30 000 caracteres de texto normalizado, tanto pegado como extraído de un PDF (una página muy densa se saltaría el límite de páginas). El texto pegado vacío también se rechaza. En ningún caso se llama al LLM.
- **Proceso aparte para cada PDF** (`pdf_worker.py`): un PDF de pocos KB puede expandirse a gigabytes u ocupar la CPU durante minutos, y los límites anteriores no lo evitan. `from_pdf` lanza un proceso con 10 s y 384 MB como máximo, y lo mata si se agota el tiempo.
  - La carta entra y sale por tuberías, nunca por disco.
  - El proceso se pone el tope de memoria antes de cargar el parser: `RLIMIT_AS` en Linux, Job Object en Windows. Si no puede, no analiza el PDF. macOS no aplica el tope de forma fiable.
  - Se analiza **un solo PDF a la vez**, para que la memoria de varios no se sume. Si el turno no llega en 10 s, el error es `servidor_ocupado`.
  - Un PDF dañado da `pdf_invalido`. Un fallo inesperado del parser también, pero además deja en el log la clase de la excepción y el lugar, nunca su mensaje.

### 2. Anonimización (local, antes de cualquier llamada externa)
- **Reglas** (regex) para lo estructurado: DNI/NIE, matrícula, código postal + dirección, nº de expediente, códigos de validación, usuario/contraseña, IBAN, email, teléfono de particulares.
- **NER** con Microsoft Presidio + modelo de spaCy en español para nombres de persona y direcciones.
- Se sustituye por marcadores (`[NOMBRE_1]`). No se rehidrata: la explicación no necesita los datos personales.
- **Control final**: si tras anonimizar alguna regla vuelve a detectar un identificador, no se llama al modelo.

#### Reglas y casos dudosos
Implementado en `anonymize.py` (`redact_identifiers`, `assert_clean`; `anonymize` las combina con el NER). Marcadores: `DNI`, `NIE`, `MATRICULA`, `IBAN`, `EMAIL`, `TELEFONO`, `CP`, `EXPEDIENTE`, `REFERENCIA`, `CSV`, `USUARIO`, `CONTRASENA`. El mismo valor recibe siempre el mismo marcador en una carta.

- **Propagación:** cuando una regla detecta un valor (por su formato o por su etiqueta), se anonimizan también todas sus demás apariciones en la carta, aunque no lleven etiqueta y aunque cambien espacios, puntos o guiones ("Nº DE EXPEDIENTE: 52731964" → también "denuncia-52731964"). No se propagan los valores de menos de 4 caracteres ("PIN: 12"), para no borrar números corrientes.
- **Referencias de pago** (`REFERENCIA`): el número de `Identificación:` de la carta de pago (seis cifras o más tras los dos puntos, así que "identificación del conductor" no cuenta) y la `Clave de liquidación` de la Agencia Tributaria. El número tras `Referencia:` sigue siendo `EXPEDIENTE`.
- **DNI/NIE enmascarado** como en las notificaciones oficiales (`***5137**`, `****7413*K`, `X***6402*R`): se anonimiza como `DNI` si tiene al menos dos asteriscos y tres cifras visibles. El control final usa exactamente las mismas reglas, y su error solo indica categorías y número, nunca los valores.

Se **conservan** los datos del organismo cuando se pueden distinguir:
- Teléfonos de servicio (900/901/902; los cortos como 060 o 012 no tienen formato de teléfono personal) y teléfonos en una **misma frase** que dice "atención al ciudadano", "información" o "teléfono de atención". Mencionar al organismo ("Ayuntamiento", "Policía Local" o su nombre) **no** basta: el teléfono del ciudadano suele aparecer junto a él.
- Emails con dominio institucional (`gob.es`, `dgt.es`, `gva.es`…) o con buzón de rol (`registro@`, `info@`, `atencion@`…) fuera de webmail gratuito (Gmail, Hotmail…).

Casos dudosos (ante la duda se anonimiza):
- El **código postal de la sede** se anonimiza siempre: no se distingue del CP del ciudadano.
- El **teléfono del organismo** sin una de esas frases (p. ej. "Policía Local: 96 251 00 01") se anonimiza: se pierde un dato útil, pero no se arriesga una fuga.
- Un **teléfono del ciudadano** en la misma frase que "información" o "atención al ciudadano" se conservaría por error. Es poco probable en estas cartas; se medirá con la métrica de fugas de las evals.
- La frase se delimita por `.`, `;`, `!`, `?`, `·`, `|` o salto de línea. Una abreviatura ("Tel. de atención") puede cortarla antes de tiempo; el efecto es anonimizar de más, nunca de menos. Por eso los valores de usuario y contraseña no incluyen la puntuación de cierre: si se la comieran, dos frases se unirían.
- Se conservan todos los **emails de dominio institucional**, también los nominales (p. ej. el de un instructor). No son del ciudadano, pero son datos personales; queda para revisar con las evals.
- **Matrículas antiguas** (`V-1234-AB`) solo se detectan en mayúsculas, para no confundir con texto normal; las anteriores a 1971 (solo dígitos) y las actuales con separadores con espacios (`1234 - BCD`) no se detectan.
- **Falsos positivos** aceptados (anonimizar de más): números de 5 dígitos entre 01000 y 52999 sin `€` → `CP`; año seguido de una sigla de 3 consonantes ("Resolución 2026 DGT") → `MATRICULA`; 7–8 cifras seguidas de una letra suelta ("pagó 20000000 a") → `DNI`.
- **Nº de expediente, CSV y credenciales** solo se detectan detrás de una etiqueta ("Expediente", "Denuncia nº", "CSV", "Usuario"…); sin ella no se detectan. "Denuncia" y "Boletín" solo cuentan como etiqueta con "nº" o con dos puntos, porque son palabras habituales de la carta. Las credenciales sin `:` solo se detectan si el valor contiene una cifra.
- No se valida la letra de control del DNI/NIE: una errata no debe dejar pasar el dato. Un DNI sin letra solo se detecta con su etiqueta (`DNI`, `NIF`).

#### NER: nombres y direcciones
Implementado en `ner.py` (`find_entities`) y combinado con las reglas en `anonymize(document)`: primero las reglas, después el NER sobre el texto ya redactado (nunca ve un DNI) y al final la propagación, común a las dos capas. Marcadores: `NOMBRE`, `DIRECCION`.

- **Presidio + spaCy** (`es_core_news_md`, ver más abajo) solo para personas (`PER` → `NOMBRE`). Se ignoran `LOC`, `ORG` y `MISC`: un municipio o un organismo no identifican al destinatario, y conservarlos mantiene quién emite la carta. El registro de Presidio arranca vacío: no se cargan sus reconocedores predefinidos (en inglés).
- **Patrones propios**, porque spaCy falla con el texto en mayúsculas habitual en estas cartas:
  - nombre tras una etiqueta (`Nombre:`, `Titular:`, `Interesado/a:`, `Destinatario/a:`, `Denunciado/a:`, `Conductor/a:`, `Recurrente:`, `Deudor/a:`), también en mayúsculas y en orden "APELLIDOS, NOMBRE";
  - nombre de dos o más palabras tras un tratamiento (`D.`, `Dña.`, `Don`, `Doña`, `Sr.`, `Sra.`) y el firmante tras `Fdo.:`;
  - domicilio tras `Domicilio:` o `Dirección:` hasta el fin de línea, una `|` o un marcador (`[CP_1]`);
  - dirección con tipo de vía (`C/`, `Calle`, `Avda.`, `Plaza`, `Pº`, `Ctra.`…), nombre y número o `s/n`, con piso y puerta opcionales.
- **Excepciones (entidades públicas):** así el organismo emisor y sus cargos no se anonimizan.
  - Una detección de spaCy se descarta si **contiene** un término público (Ayuntamiento, Alcalde/Alcaldía, Concejal, Policía, Guardia Civil, Tráfico/DGT, Jefatura, Dirección General, Juzgado, Junta, Registro, Agente, Ley, Real Decreto, Reglamento, Anexo…; lista en `_PUBLIC_TERMS`).
  - Tras un tratamiento o una etiqueta de persona (`D.`, `Interesado:`, `Fdo.:`) solo se descarta si **empieza** por un cargo u organismo (`_OFFICES_AND_BODIES`: "Fdo.: El Alcalde"). Un apellido como "Junta", "Registro" o "Ley" sigue siendo un nombre ("D. Pedro Junta Ramos").
  - Un valor con palabras de estado ("Conductor: NO IDENTIFICADO", "DESCONOCIDO") no es un nombre.
- Las etiquetas de nombre solo cuentan al **abrir un campo** (inicio de línea o tras `;`, `|`, `·`): "HECHO DENUNCIADO: CIRCULAR A…" no es un nombre.
- Una detección de spaCy se **corta en el salto de línea** o separador de campo, para no tragarse la etiqueta siguiente ("Plazo…", "Importe…").
- Los tipos de vía habituales (calle, avenida, plaza, paseo, camino, carretera, C/) se reconocen en cualquier caja; los que también son palabras corrientes (Ronda, Partida, Pasaje…), solo con mayúscula.
- Si dos detecciones se solapan, gana la más larga (una dirección contiene "Dr. Cajal").

Casos dudosos (ante la duda se anonimiza):
- La **dirección de la sede** del organismo ("Plaza Doctor Cajal 1") se anonimiza, igual que su CP: no se distingue de la del ciudadano.
- Los **nombres de funcionarios** (firmante, instructor con nombre) se anonimizan: son datos personales y no hacen falta para explicar la carta. Si el nombre va unido al cargo en la misma detección ("Fdo.: El Alcalde, Juan…"), el patrón lo descarta y queda en manos de spaCy.
- El **lugar de la infracción** (`Lugar de la infracción: CARRETERA DE LIRIA S/N`) se conserva: no es el domicilio de nadie.
- Las variantes con o sin tilde de un mismo nombre ("PEREZ" / "Pérez") reciben marcadores distintos y no se propagan entre sí.
- El control final (`assert_clean`) sigue siendo solo de reglas (ADR 003): no vuelve a pasar el NER.

- spaCy solo cuenta si la persona tiene **al menos dos palabras con mayúscula**: las detecciones de una palabra ("Garantías", "Administraciones") eran falsos positivos. Un nombre de pila suelto tras una etiqueta lo cubren los patrones.

**Modelo: `es_core_news_md` 3.8.0**, fijado en `pyproject.toml` por la URL de su wheel, para que `uv sync --locked` lo instale igual en local, en la CI y en Docker. Presidio se configura solo con español (proveedor de NLP con `es`, `supported_languages=["es"]`): no carga ni descarga el modelo en inglés que usa por defecto, y hay un test que lo comprueba. Comparación (Windows, Python 3.12, 2026-12-03):

| | `md` | `lg` |
|---|---|---|
| RSS del proceso con el analizador cargado | 327 MB | 877 MB |
| Carga del modelo | 1,0 s | 0,9 s |
| `anonymize`, carta de ~10 000 caracteres (caso 01)¹ | 150–240 ms | 160 ms |
| Tests de anonimización | todos pasan | todos pasan |
| Caso 01 | mismas detecciones | mismas detecciones |
| Caso 02 | — | 1 detección más de dos palabras sin confirmar si es un nombre |

`lg` no detecta claramente más y necesita más del doble de RAM, que es lo que más encarece un servidor (ADR 005).

¹ El tiempo depende de la máquina: 150–180 ms en una medición y 210–240 ms en otra, con la misma carta. Para el caso 02 (~4 500 caracteres), 75–115 ms.

### 3. Clasificación (LLM pequeño y barato)
- Salida: `soportado` (bool), `tipo_documento` (denuncia, resolución sancionadora, resolución estimatoria/archivo, requerimiento de identificación, otro), `emisor`, `tipo_carta` (solo para `otro`: qué es en pocas palabras), `confianza`.
- Implementado en `classify.py` (`classify(doc, llm)`, prompt en `prompts/classify.md`, modelo `ModelTier.CLASSIFY`). Recibe un `AnonymizedDocument`, nunca el texto original.
- Regla clave del prompt (caso 02): el tipo lo decide la **parte dispositiva** (lo que se resuelve o acuerda), no los datos de la denuncia que la resolución transcribe al principio; los plazos de recurso no cambian el tipo.
- `soportado` se deriva por código del tipo (`otro` ⇒ no soportado): si el modelo se contradice, manda el tipo.
- No soportado → se responde sin pasar al paso 4 con "Este tipo de carta aún no está soportado.", más el tipo y el emisor si se conocen (`unsupported_message`).
- El emisor solo se muestra si **consta literalmente en la carta**: `classify` lo busca en el texto anonimizado con la misma normalización y la misma regla que las citas (`verify.normalize` + `quote_in_text`: sin mayúsculas, tildes ni espacios repetidos, sobre límites de palabra) y, si no aparece o contiene un marcador de anonimización (`[NOMBRE_1]`…), lo pone a `null`. Motivo: si la carta no nombra al organismo, el modelo lo deduce de la dirección del destinatario (caso 02: "Ayuntamiento de Alicante" en vez de Cheste), y eso es un dato inventado. Consecuencia: un emisor que el modelo reformula ("Ayto." → "Ayuntamiento") también se descarta.

### 4. Extracción estructurada (LLM)
Esquema (Pydantic), resumido:
```
veredicto: { accion: "si" | "no" | "revisar", frase: str, cita: str }
que_es: str
opciones: [ { descripcion, plazo_texto, excluyente: bool, cita } ]
importe / puntos: { valor, cita } | null
donde: [ { canal, cita } ]
recursos: [ { tipo, plazo_texto, opcional: bool, cita } ]
no_indicado: [ str ]          # "la carta no indica…"
```
- Instrucción clave del prompt: plazos **tal como los dice la carta**; los recursos son siempre opcionales; si un dato no aparece, va a `no_indicado`.
- Implementado en `extract.py` (`extract(doc, classification, llm)`, prompt en `prompts/extract.md`, modelo `ModelTier.EXTRACT`). Solo acepta cartas clasificadas como soportadas; el modelo recibe el tipo clasificado (y el emisor, si consta) delante del texto anonimizado.
- El prompt aplica la misma regla que la clasificación (manda la parte dispositiva), pide en `deadline_text` solo la duración tal cual y dentro de la cita (o, si la carta da una fecha límite escrita para esa opción, esa fecha tal cual: "Fecha límite: 23/04/2026"; una fecha escrita no es una fecha calculada), que no se omita ninguna opción que ofrezca la carta (p. ej. pagar sin descuento), deja en `amount` el importe completo de la multa (el reducido va en su opción) y excluye de `appeals` los recursos que la carta menciona para después (tras pagar o cuando la denuncia pase a ser sanción). Los ejemplos (few-shot) son cartas **inventadas**: los casos del corpus no se usan, para no contaminar las evals.
- El prompt también pide (#61): que la opción de pago cite la línea de la carta de pago **hasta su importe**, aunque haya referencias anonimizadas en medio (un marcador en una cita está permitido; en las frases, no), para que el importe de la descripción esté en su cita y la opción no se pierda por `cifra_fuera_de_cita`; y que "no hacer nada" no lleve plazo (los plazos de ejecución de la sanción o de recurso que vienen después no son plazos para actuar) y cite la consecuencia, no la condición.
- **Lenguaje claro** (#67). El prompt pide además:
  - Palabras corrientes en vez de términos jurídicos ("definitiva" por "firme"). El nombre de un recurso se conserva, porque hace falta para presentarlo, y se explica entre paréntesis. La explicación solo define el término: no añade consecuencias que la carta no diga.
  - En `not_stated`, solo datos que la carta no contiene, sin cifras ni comentarios. Un "Puntos: 0" es un dato y va en `points`.
  - Como cita del veredicto, la frase que lo decide, completa: en una resolución, lo que pasa con la multa; en una denuncia, lo que ocurre si no se hace nada. Los saltos de línea del PDF no terminan la frase (el modelo cortaba ahí la cita del caso 02).
  - En "no hacer nada", el aviso de los recargos o intereses si la carta los menciona.
- **Opciones y citas** (#85). En `Option`, la cita es el **primer campo**: el modelo rellena los campos en orden, así que escribe la descripción con la cita ya elegida. El prompt pide descripciones sin cifras salvo las que estén en su cita, y que la cita contenga la acción y su plazo. Consecuencia: si la carta da el importe reducido lejos de la frase del plazo, la descripción no lo muestra.
- **Sin recuento de opciones** (#85). "Tienes dos opciones" contiene la cifra `2`, que la carta puede no tener. Se pide en el prompt que no se cuenten, y `verify.py` sigue tratando ese número como cifra. Se descartó la excepción por código (ignorar un número seguido de "opciones" o "vías"): dejaría pasar un número sin comprobar, que sería falso si la verificación descarta una de las opciones.
- Postproceso por código: todos los recursos quedan con `opcional = true`, sea cual sea el tipo de carta y diga lo que diga el modelo: nadie está obligado a recurrir. Las citas no se comprueban aquí, sino en el paso 5.
- **Regla por código: un recurso nunca es una opción** (`move_appeal_options`, #85). Algunas cartas ofrecen "pagar o recurrir" y el modelo repetía el recurso en `opciones`, que es una obligación no esperada (fallo crítico).
  - Se reconoce por la acción con la que **empieza la descripción** ("Recurrir…", "Presentar un recurso…"), no por la cita: la de pagar con descuento puede decir que se renuncia al recurso. Las formas coloquiales ("Pedir al Ayuntamiento que revise…", "Acudir a un juez…") solo cuentan si la cita nombra un recurso y no se habla de alegaciones.
  - Si los tipos que nombra (reposición, contencioso, alzada) ya están en `recursos`, se descarta. Si falta alguno o no se reconoce, se **mueve** a `recursos` con su plazo y su cita, para no perderlo.
  - En los dos casos se registra en la traza del paso de extracción con el motivo `recurso_en_opciones`. Las tres reglas se aplican en este orden: `drop_do_nothing_options`, `move_appeal_options` y `drop_complaint_appeals`. Así, en una denuncia, el recurso movido también se elimina.
  - Límites: una redacción que no empiece por esas acciones no se detecta, y si el recurso equivalente de `recursos` cae después en la verificación, se pierde (una omisión, no un dato falso).
- **Regla por código: "No hacer nada" solo es una opción en una `denuncia`** (`drop_do_nothing_options`, #85). En una denuncia es una elección real: el procedimiento sigue solo. En una resolución o un requerimiento sería presentar el incumplimiento como una alternativa más; su consecuencia (recargos, sanción) va en la descripción de la acción exigida. Se reconoce por el principio de la descripción y se registra en la traza del paso de extracción con el motivo `no_hacer_nada_fuera_de_denuncia`. Límite: si una denuncia se clasificara con otro tipo, perdería esa opción.
- **Regla por código: en una `denuncia` no hay recursos** (`drop_complaint_appeals`, #61). Una denuncia es un acto de trámite: todavía no hay resolución que recurrir, y los recursos que menciona (el contencioso "en el plazo de dos meses" tras pagar o cuando la denuncia pase a ser la sanción) son contra un acto futuro. Se vacía `recursos` y cada uno se registra en la traza del paso de **extracción** con el motivo `recurso_en_denuncia` (ruta y motivo, sin la cita). Motivo de hacerlo por código y no solo por prompt: mostrarlo es un plazo no esperado (fallo crítico) que aparecía en 1 de cada 3 ejecuciones del caso 01; el prompt lo corrige en las evals, pero tres ejecuciones limpias no prueban que no vuelva a salir, y la regla lo garantiza. Coste aceptado: si una resolución sancionadora se clasificara como denuncia, se perderían sus recursos (una omisión, no un dato falso).

### 5. Verificación de citas (código)
- Cada `cita` se busca en el texto anonimizado: coincidencia **exacta** tras normalizar ambos textos (NFKC, comillas y guiones unificados, palabras partidas a final de línea unidas, espacios colapsados, sin mayúsculas ni tildes). Sin coincidencia aproximada: un "20" por un "30" o un "NO" que falta cambian el significado (ADR 006).
- **Una coincidencia no puede partir un número** (#85). Vale para la cita dentro de la carta y para el importe, los puntos o el plazo dentro de su cita: "veinte euros" no está en "ciento veinte euros", ni "cinco euros" en "treinta y cinco euros", "100 €" en "1.100 €" o "50 €" en "100,50 €" (ni en "100'50 €"). Tampoco "artículo 52" en "artículo 52.1" ni "de 9:00" en "de 9:00-14:00". Sí se pueden omitir los decimales nulos ("100" en "100,00 €"). Los grupos de tres cifras separados por un espacio, como recomienda la RAE, son un solo número: "100 €" no está en "1 100 €". A cambio, dos números seguidos de una tabla o de dos líneas ("Puntos: 2" y debajo "300 €") se leen como uno solo y sus partes se descartan. Límite: no se reconocen los decimales con letras ("veinte coma cinco").
- Dato sin cita verificada → **se descarta** y se registra.
- Si se descarta la cita del veredicto → el veredicto pasa a `revisar` ("puede haber algo que hacer; revisa la carta o consulta al organismo").
- **Un `si` necesita al menos una opción verificada.** Si el veredicto es `si` y no queda ninguna opción (se descartaron todas o el modelo no dio ninguna), pasa a `revisar` con el motivo `sin_opciones_verificadas`. El prompt de extracción pide que la acción exigida (p. ej. identificar al conductor en un requerimiento) vaya también en `options`.
- **Cifras de los textos libres.** También se comprueban las cifras (importes, plazos, fechas, porcentajes, teléfonos…) de `options[].description`, `where[].channel`, `appeals[].kind`, `what_it_is`, `verdict.sentence` y `not_stated`:
  - Una cifra es un número escrito con dígitos, con sus separadores (`100,00`, `1.000`, `23/04/2026`) y un `%` o `€` pegado si lo lleva. Los marcadores de anonimización (`[EXPEDIENTE_1]`) no cuentan.
  - Se compara con la misma normalización que las citas, y además: los números escritos con letras de cero a cien se convierten a dígitos ("VEINTE DIAS" ≡ "20 días", "treinta y un" ≡ "31"); "un", "una" y "uno" solo cuentan como cifra delante de una unidad (día, mes, año, semana, hora, minuto, euro, céntimo, punto), así que "un mes" ≡ "1 mes", pero "un recurso" no es una cifra; se ignoran los decimales nulos (",00", ".00" o "'00": "100,00 €" ≡ "100 €", pero "100,50 €" es otra cifra); se ignora el espacio antes de `%` y `€` ("50 %" ≡ "50%"); y "euros" tras un número equivale a `€` ("45 euros" ≡ "45 €", en los dos sentidos). Un importe necesita su unidad: "45 euros" no se valida con un "45" suelto ni con "45 días".
  - La cifra tiene que aparecer **entera**: "100" no vale dentro de "1000", "100,50" ni "1.100". Fuera de lo anterior no hay equivalencias. Un texto con un número escrito con letras por encima de cien ("ciento veinte", "doscientos", "mil") no se puede verificar y falla siempre. Si está en la cita, tampoco valida nada: "ciento veinte euros" no respalda "20 €". En la cita o en la carta, el "ciento" de un porcentaje no cuenta como número: "50 por ciento y 20 días" sí respalda "20 días". Si justo detrás va otro número ("artículo 91.2 por ciento veinte euros") o delante va "una" ("una por ciento veinte euros"), puede ser un importe y no se trata como porcentaje. Ante la duda se descarta: "doscientos y 500 euros" se toma por un solo número y no respalda "500 euros".
  - **Opciones, canales y recursos:** toda cifra de `description`, `channel` o `kind` tiene que estar en la **cita de ese elemento**. Si no, el elemento se descarta con el motivo `cifra_fuera_de_cita`.
  - **Veredicto y "qué es":** toda cifra de `verdict.sentence` y de `what_it_is` tiene que estar en la carta. Si no, el veredicto pasa a `revisar` y se registra con el motivo `cifra_fuera_de_carta`; un `what_it_is` que falla se sustituye por una frase fija sin cifras.
  - **`not_stated`:** toda cifra de cada frase tiene que estar en la carta. Si no, se quita esa frase (motivo `cifra_fuera_de_carta`); el veredicto no cambia.
  - Límite: es una comprobación de **existencia**, no de atribución. Una cifra que sí está en la carta pero se aplica mal (p. ej. un plazo de una opción presentado como el de todas en la frase del veredicto) no se detecta; eso se ataca en el prompt y se mide con las evals.

### Orquestación (`pipeline.py`)
`explain(source, llm, *, limits)` encadena los cinco pasos sobre texto pegado (`str`) o un PDF (`bytes`) y devuelve un resultado tipado, discriminado por `status`:
- `soportado` (`SupportedResult`): clasificación + `VerifiedExplanation`.
- `no_soportado` (`UnsupportedResult`): clasificación + el aviso de `unsupported_message`. No se llama a la extracción.
- `error` (`ErrorResult`): `PipelineErrorKind` + un mensaje fijo en español (`ERROR_MESSAGES`), sin texto de la carta. Tipos: `pdf_escaneado`, `fichero_demasiado_grande`, `demasiadas_paginas`, `pdf_invalido`, `pdf_sin_tiempo`, `pdf_sin_memoria`, `servidor_ocupado`, `texto_vacio`, `texto_demasiado_largo`, `fuga_detectada` (el control `assert_clean` se ejecuta antes de la primera llamada al LLM, además de dentro del cliente) y `fallo_llm` (negativa, truncado, salida inválida o error de red/API: `AnthropicClient` convierte los errores del SDK en `LLMError`). Cualquier otra excepción es un bug y se propaga.

Cada resultado lleva una **traza** (`Trace`) para las evals y los logs: por paso, la duración, el modelo usado (`LLMClient.model_for`), los conteos de marcadores de la anonimización, los campos descartados con su motivo (sin la cita) y el error si lo hubo; además, el origen, el nº de páginas, la longitud del texto y el tiempo total. Los modelos de la traza solo contienen valores generados por el código (enumerados, números, rutas de campo como `options[0]` y categorías del anonimizador), así que no pueden llevar texto de la carta. Al terminar se registra una línea de log en JSON con el estado y la traza (`logs.py`).

### Presentación
- Página única: subir PDF o pegar texto → resultado.
- Orden fijo: veredicto → qué es → opciones con plazo y cita → importe y puntos → dónde → recursos (los opcionales, marcados) → "la carta no indica…". Avisos: el legal va en el pie de todas las páginas; el de privacidad, en el formulario; y cada explicación termina con el aviso fijo de comprobar fechas e importes en la carta original.
- Implementado en `web/app.py` (FastAPI + plantillas Jinja en `web/templates/`, CSS propio en `web/static/`):
  - `GET /` → formulario; `POST /explicar` (campos `archivo` o `texto`, solo uno) → `pipeline.explain` y la vista del resultado. El endpoint es síncrono: FastAPI lo ejecuta en su pool de hilos, porque el pipeline bloquea.
  - **Mejora progresiva:** sin JavaScript el formulario envía la página completa; con HTMX (cabecera `HX-Request`) solo se devuelve e inserta el fragmento del resultado. HTMX 2.0.4 va **vendorizado** en `web/static/htmx.min.js` (sin CDN: ningún tercero ve la visita). Su hash SRI (`sha384-HGfztofotfshcF7+8n44JQL2oJmowVChPTg48S+jvZoztPfvwD79OC/LTtG6dMp+`) se comprobó contra el publicado en la documentación oficial de htmx para la v2.0.4 y va en el atributo `integrity` del `<script>`: si se actualiza HTMX, se actualizan los dos.
  - **Carta de ejemplo (#69):** `GET /ejemplo` muestra el resultado precalculado de una denuncia inventada (`web/example/carta.txt`, ya con marcadores) y su explicación escrita a mano (`web/example/explicacion.json`). `web/example.py` le aplica las mismas reglas de producto que el pipeline y `verify`; un test exige que no se descarte nada. No llama al modelo ni cuenta para los límites, y lleva la franja «Carta de ejemplo». Sus fechas son inventadas: sin cuenta atrás (ADR 009).
  - **Arrastrar el PDF:** `web/static/dropzone.js` asigna el archivo soltado al `<input type="file">`, muestra su nombre y tamaño y avisa si no es un PDF o supera el máximo. No lee el contenido ni envía nada: el archivo sale al pulsar «Explicar mi carta» y el servidor repite las comprobaciones. Sin JavaScript se usa el campo nativo.
  - **Estilos:** `web/static/style.css`, con las variables y los componentes de `diseno-v2.md`. Las fuentes (Inter y Space Grotesk, subconjunto latino) se sirven desde `web/static/fonts/`, con su licencia OFL al lado (ADR 008).
  - Códigos HTTP: 200 para `soportado` y `no_soportado`; 422 si falta la carta (o llegan las dos entradas) y para los demás errores de ingesta y `fuga_detectada`; 503 para `fallo_llm`, `servidor_ocupado` y el límite diario. Además, 429 (límite por IP), 413 (petición demasiado grande), 400 (formulario ilegible) y 500 (error inesperado), con un aviso fijo. La meta `htmx-config` hace que HTMX inserte también todas esas respuestas.
  - Solo se pinta la `VerifiedExplanation`: nunca los `dropped_items` ni la traza. Los mensajes de error son los fijos de `ERROR_MESSAGES`, más una sugerencia por tipo.
  - En cada opción solo va en negrita la acción (la primera frase de la descripción, o lo que hay antes de `:` o `;`); la explicación va en texto normal.
  - En las citas, los marcadores de anonimización (`[NOMBRE_1]`, `[REFERENCIA_1]`…) se muestran como "(dato personal oculto)". Los plazos se muestran tal como los dice la carta, precedidos de "Plazo:" salvo si ya empiezan por "Fecha límite".
  - El `LLMClient` se obtiene con la dependencia `get_llm` (un `AnthropicClient` compartido); los tests la sustituyen por `FakeLLMClient`.

## Evaluaciones

```
evals/
├── corpus/            # cartas anonimizadas o sintéticas (.txt)
├── gold/              # respuestas esperadas anotadas a mano (.yaml)
├── jargon.yaml        # jerga que no puede aparecer sin explicación
├── run_evals.py       # ejecuta el pipeline sobre el corpus y calcula métricas
└── results/           # resultados por fecha y hora (una ronda por fichero) + resumen
```
- Métricas del PRD: veredicto correcto, plazos/obligaciones inventados (no están en la carta), no esperados (están, pero el gold no los incluye o los prohíbe) y omitidos, citas verificadas, clasificación, fugas de datos personales.
- Métricas de lenguaje claro (#67), también por código: términos de `evals/jargon.yaml` sin explicar, frases de `not_stated` que no son un dato ausente, cita del veredicto que contiene entera una de las del gold y datos obligatorios (`must_mention`) que faltan en la descripción de una opción. No son fallos críticos (⚠️).
- Fugas: se comprueba por código que ningún identificador del gold aparece en lo enviado al LLM.
- Implementado en `evals/run_evals.py` (detalle de cada métrica en `evals/README.md`). Cada carta se ejecuta varias veces (3 por defecto, ADR 007). Las opciones y recursos se emparejan con el gold por sus citas, y un plazo coincide con el `deadline_text` o el `deadline_date` del gold. Las fugas se comprueban sobre lo enviado al LLM (guardado solo en memoria): reglas, marcadores del gold y el valor ficticio de cada dato de las cartas sintéticas. El coste sale de los tokens que registra `AnthropicClient.usage` y de `evals/prices.yaml`. Cada ejecución guarda la salida del pipeline (solo cita el corpus anonimizado), así que `--rescore` vuelve a puntuarla con el gold actual sin llamar a la API.
- Sintéticas separadas: resultados reportados aparte.
- Ejecución: local con un comando y en GitHub Actions bajo demanda (`workflow_dispatch`) para controlar coste.

## Stack

| Pieza | Elección | ADR |
|---|---|---|
| Lenguaje y backend | Python 3.12 + FastAPI | 001 |
| Frontend | Plantillas Jinja + HTMX (sin build de frontend) | 001 |
| LLM | Claude vía API: modelo pequeño para clasificar, intermedio para extraer; salida estructurada, sin temperatura (`effort` por tarea). `llm.py`: `LLMClient`, `AnthropicClient` (modelos en `CARTA_CLARA_MODEL_CLASSIFY` / `CARTA_CLARA_MODEL_EXTRACT`), `FakeLLMClient` para tests | 002, 007 |
| Anonimización | Presidio + spaCy (es) + regex propias | 003 |
| Verificación de citas | Código propio (coincidencia exacta tras normalizar) | 004, 006 |
| PDF | `pdfplumber` | — |
| Validación | Pydantic | — |
| Tooling | `uv`, `ruff`, `pytest`, pre-commit | — |
| Ejecución | Imagen Docker en local; sin despliegue público en la v1 | 005 |

## Seguridad y coste

Ejecución con Docker, configuración para publicar la app, valores de los límites y contenido de los logs: `03-operacion.md`. Implementado en `web/protection.py` y `logs.py`.

- Sin base de datos ni almacenamiento: todo en memoria durante la petición. Starlette vuelca a un fichero temporal las subidas de más de 1 MB; se sube ese umbral por encima del tamaño máximo para que la carta no toque el disco.
- **Logs** en JSON, sin texto de cartas ni IP. Un error inesperado no llega a uvicorn, que registraría su mensaje (puede citar la carta): se anotan solo la clase y el lugar. Por el mismo motivo se desactiva la telemetría de FastAPI, activa por defecto.
- **Límite por IP** en `POST /explicar`, en memoria y antes de leer el cuerpo (por eso es middleware: FastAPI lee el cuerpo antes de las dependencias). Necesita un solo worker.
- **Límite diario** de cartas para toda la demo, también en memoria. La carta se cuenta justo antes de su primera llamada al LLM (`DailyLimitedLLM`): así no se supera con envíos simultáneos ni se agota con ficheros inválidos.
- **Límite de gasto** mensual en la cuenta del proveedor del LLM.
- **Caché del prompt de sistema** (#85). `AnthropicClient` marca el prompt con `cache_control` (5 minutos); la carta va en el mensaje de usuario, fuera del bloque marcado, y `assert_clean` se ejecuta antes de cada llamada igual que sin caché. La primera carta tras 5 minutos sin uso paga la escritura (un 25 % más que la entrada normal); las siguientes leen el prompt por entre un 5 % y un 10 % de su precio. Los tokens de caché se registran en `LLMUsage` y en el log `llm_call`.
- **Cabeceras de seguridad** en todas las respuestas. La `Content-Security-Policy` solo admite recursos propios, sin código ni estilos en línea: no se puede usar `hx-on` ni `style=`, y el comportamiento del formulario va en `web/static/app.js`.
- La API key solo en el servidor, como variable de entorno.

## Estructura del repo

```
/
├── CLAUDE.md
├── README.md
├── src/carta_clara/
│   ├── ingest.py
│   ├── pdf_worker.py   # proceso aparte que lee el PDF, con memoria limitada
│   ├── anonymize.py
│   ├── classify.py
│   ├── extract.py
│   ├── verify.py
│   ├── pipeline.py     # orquestación: explain() + traza
│   ├── schemas.py
│   ├── logs.py         # logs en JSON, sin contenido
│   ├── prompts/
│   └── web/            # FastAPI + plantillas; protection.py: límites y cabeceras
├── tests/              # tests deterministas (anonimización, verificación, ingesta)
├── evals/
├── docs/
│   ├── 00-descubrimiento.md
│   ├── 01-prd.md
│   ├── 02-arquitectura.md
│   ├── 03-operacion.md
│   ├── metodo-de-trabajo.md
│   ├── adr/
│   └── demo/           # GIF del README
├── Dockerfile
└── .claude/
```
