# Carta Clara

**In English:** Carta Clara explains Spanish traffic fines in plain language. It first answers "do I have to do anything?", then lists the options and deadlines. Code checks that every deadline, amount and appeal has a literal quote in the letter; anything without one is not shown. Personal data is replaced locally before the text reaches the model (Claude), and nothing is stored. It runs with Docker and your own API key. The app and the docs are in Spanish.

---

> ¿Te ha llegado una multa o una resolución y no sabes si tienes que hacer algo?
> Carta Clara te lo dice en una frase, y cada plazo e importe viene con la cita literal de tu carta.

La v1 explica **sanciones de tráfico** de ayuntamientos y de la DGT, en castellano.

## El problema

Las cartas de la administración cuesta entenderlas, y equivocarse sale caro: se pierden plazos, se pagan recargos o se hacen trámites que no hacían falta.

El proyecto nace de un caso real. Un ayuntamiento archivó una multa errónea, pero la carta empezaba con los datos de la denuncia ("GRAVE", "SANCIÓN: 100€"), decía que la archivaba a mitad de la segunda página y terminaba con plazos de recurso. Quien la recibió creyó que tenía que volver a pagar o recurrir, y no tenía que hacer nada.

Un asistente de IA genérico puede explicar una carta, pero no garantiza que los plazos que menciona estén en ella. Carta Clara sí lo comprueba:

- **Primero, el veredicto:** tienes que hacer algo, no tienes que hacer nada o revisa la carta.
- **Cada dato, con su cita:** un plazo, importe, obligación o recurso solo se muestra si el código encuentra su cita literal en la carta.
- **Lo que falta, se dice:** si la carta no da un dato relevante, aparece en "La carta no indica…".
- **Privacidad:** los datos personales se sustituyen en el servidor antes de llamar al modelo, y no se guarda ni la carta ni la respuesta.

## Demo

### La interfaz

![Página de inicio de Carta Clara: el título «¿Tienes que hacer algo con esta carta?» y el formulario para subir el PDF o pegar el texto, con el enlace a una carta de ejemplo](docs/demo/inicio.png)

| Tienes que hacer algo | No tienes que hacer nada |
|---|---|
| ![Resultado «Sí, tienes que hacer algo»: el importe de la multa y tres opciones para elegir, cada una con su plazo; la que tiene fecha límite muestra los días que quedan y el botón «Añadir al calendario»](docs/demo/resultado-si.png) | ![Resultado «No tienes que hacer nada»: el recurso de reposición aparece como opcional, con su plazo, y después dónde hacerlo](docs/demo/resultado-no.png) |

![Tarjeta «Todavía no podemos explicar esta carta» ante un recibo del IBI, con los botones «Probar con otro archivo» y «Pegar el texto»](docs/demo/no-soportada.png)

<img src="docs/demo/movil-resultado-si.png" width="300" alt="El resultado «Sí, tienes que hacer algo» en un móvil: el veredicto arriba, con el botón de compartir, y debajo el importe y las opciones">

- **Primero, el veredicto**, en su color: sí, no o revisa la carta.
- **Cada dato, con su cita:** «Lo que dice la carta» despliega la frase literal, y «Ver en la carta» la señala en el texto anonimizado.
- **Plazos tal como los dice la carta.** Solo cuando dan una fecha exacta, el navegador añade los días que quedan y un archivo de calendario ([ADR 009](docs/adr/009-cuenta-atras-fechas-exactas.md)).
- **Copiar, compartir o imprimir** solo la explicación verificada, nunca la carta.
- **Funciona sin JavaScript** y sin recursos de terceros. Se usa con teclado y el contraste cumple WCAG AA.

El diseño está en [docs/diseno-v2.md](docs/diseno-v2.md) y el [ADR 008](docs/adr/008-interfaz-v2.md). Las capturas usan cartas inventadas y un cliente de LLM falso con respuestas fijas, así que no son respuestas del modelo.

### En vídeo (interfaz de la v1)

El vídeo es de la interfaz anterior. Se regrabará con la nueva en la [#135](https://github.com/CarlosRusoGarciaNavas/carta-clara/issues/135).

![Demo de Carta Clara con la interfaz de la v1 y tres cartas: una multa con cinco opciones y sus plazos, una resolución con el veredicto "No tienes que hacer nada" y un recibo del IBI que aún no está soportado](docs/demo/demo.gif)

1. **Una multa de tráfico:** hay que elegir entre varias opciones, cada una con su cita y, si lo tiene, su plazo.
2. **La resolución que la archiva:** no hay que hacer nada. Los recursos aparecen como opcionales, no como tareas.
3. **Un recibo del IBI:** no es una multa de tráfico, así que la app lo dice y no intenta explicarlo.

Las respuestas son del modelo real, grabadas en una sola toma. La espera está recortada: fue de 11,7 s, 5,4 s y 1,5 s. Las dos primeras cartas son reales y están anonimizadas; la tercera es inventada.

## Cómo ejecutarlo

Necesitas Docker y una clave de la [API de Anthropic](https://platform.claude.com). Cada carta analizada consume saldo de esa clave. En la última ronda de evaluación, la más cara costó 0,052 $.

```bash
docker build -t carta-clara .
docker run --rm -e ANTHROPIC_API_KEY=tu-clave -p 127.0.0.1:8000:8000 carta-clara
```

Abre <http://localhost:8000>. Los límites, los logs y otras opciones están en [Operación](docs/03-operacion.md).

Para desarrollar, con [uv](https://docs.astral.sh/uv/):

```bash
uv sync
cp .env.example .env                              # y pon tu clave en .env
uv run python -m uvicorn carta_clara.web.app:app --reload
uv run python -m pytest                           # no llama a la API
```

## Arquitectura

Una sola aplicación web, sin base de datos, con cinco pasos. El modelo solo interviene en dos; lo que se puede garantizar por código se hace por código.

| Paso | Qué hace | Quién |
|---|---|---|
| 1. Ingesta | Extrae el texto del PDF, en un proceso aislado con límites de tiempo y memoria, o toma el texto pegado | Código |
| 2. Anonimización | Sustituye los datos personales por marcadores como `[NOMBRE_1]`. Si después queda algún identificador reconocible, no se llama al modelo | Código (reglas, Presidio y spaCy) |
| 3. Clasificación | Decide si la carta está soportada y de qué tipo es | Claude Haiku 5.5 |
| 4. Extracción | Devuelve veredicto, opciones, plazos y recursos en un formato fijo, cada uno con su cita | Claude Sonnet 5.5 |
| 5. Verificación | Busca cada cita en la carta y descarta los datos que no la tienen. Si cae la del veredicto, pasa a "revisa la carta" | Código |

Python 3.12, FastAPI, Jinja y HTMX, Pydantic y Docker. El detalle está en [Arquitectura](docs/02-arquitectura.md).

## Resultados de las evaluaciones

Última ronda completa (2026-12-08): 28 cartas, 22 de tráfico y 6 no soportadas, con 3 ejecuciones de cada una.

| Métrica | Reales y públicas (8) | Sintéticas (20) | Objetivo |
|---|---|---|---|
| Veredicto correcto en todas las ejecuciones (solo las 22 de tráfico) | 100 % | 100 % | 100 % |
| Plazos u obligaciones inventados (no están en la carta) | 0 | 0 | 0 |
| Plazos u obligaciones no esperados (están en la carta, pero no deben mostrarse así) | 0 | 0 | 0 |
| Plazos u obligaciones omitidos | 0 % | 0 % | ≤ 5 % |
| Citas mostradas que existen en la carta | 100 % | 100 % | 100 % |
| Clasificación soportada / no soportada | 100 % | 100 % | ≥ 95 % |
| Datos personales enviados al modelo | 0 | 0 | 0 |
| Latencia media | 7,1 s | 5,0 s | — |
| Coste medio por carta | 0,015 $ | 0,007 $ | — |

**Estas cifras no predicen el resultado con cartas nuevas:**

- Los prompts se ajustaron con las mismas cartas con las que se mide. No hay un conjunto reservado.
- De las 8 cartas no sintéticas, solo 2 son reales, y las dos son del mismo ayuntamiento. Las otras 6 son impresos públicos en blanco del Ayuntamiento de Barcelona. Una de las reales es una transcripción manual de la primera de sus dos páginas.
- Las fugas de datos personales solo se miden a fondo en las sintéticas, que llevan identificadores ficticios. Las demás ya estaban anonimizadas.
- El coste medio es de cartas seguidas, con el prompt en caché.

Consulta el [informe de la ronda](evals/results/2026-12-08T1125.md) y [cómo se calcula cada métrica](evals/README.md).

### De la primera ronda a la última

🔴 es un fallo crítico, como mostrar un plazo que no toca. ⚠️ es un objetivo que no se cumple.

| Ronda | Cartas × ejecuciones | Qué cambió | Resultado |
|---|---|---|---|
| [05/12, línea base](evals/results/2026-12-05T1020.md) | 2 × 3 | Primera medición | 🔴 1: un recurso futuro, mostrado como pendiente |
| [06/12, 1](evals/results/2026-12-06T1337.md) | 2 × 3 | Prompt: sin recursos en las denuncias y citas de pago hasta el importe | 🔴 2: "no hacer nada", con un plazo que no era suyo o con una cita equivocada |
| [06/12, 2](evals/results/2026-12-06T1338.md) | 2 × 3 | Prompt: "no hacer nada" no lleva plazo | ✅ |
| [06/12, 3](evals/results/2026-12-06T1341.md) | 2 × 3 | Regla por código: una denuncia no tiene recursos | ✅ |
| [06/12, 4](evals/results/2026-12-06T1925.md) | 2 × 3 | Lenguaje claro, con métricas propias | ⚠️ Faltaba avisar de los recargos |
| [06/12, 5](evals/results/2026-12-06T1926.md) | 2 × 3 | Prompt: avisar siempre de los recargos | ✅ |
| [06/12, 6](evals/results/2026-12-06T2036.md) | **28** × 1 | Corpus ampliado, de 2 a 28 cartas | 🔴 2: recurrir, mostrado también como opción. ⚠️ Dos veredictos incorrectos |
| [08/12, 1](evals/results/2026-12-08T0025.md) | 8 × 1 | Solo la caché del prompt, con las cartas que fallaban y dos que no | ⚠️ Siguen los dos veredictos incorrectos |
| [08/12, 2](evals/results/2026-12-08T1059.md) | 2 × 1 | Prompt: plazo para alegar y jerga | ✅ |
| [08/12, 3](evals/results/2026-12-08T1100.md) | 28 × 3 | Prompt ajustado y regla por código: un recurso nunca es una opción | 🔴 4, todos en una carta: un pago que dependía de otra notificación |
| [08/12, 4](evals/results/2026-12-08T1109.md) | 3 × 3 | Prompt: lo que depende de otra carta no es una opción | ⚠️ Un dato que faltaba en una descripción |
| [08/12, 5](evals/results/2026-12-08T1111.md) | 28 × 3 | El mismo ajuste, con todo el corpus | 🔴 1: "no hacer nada" como opción ante una sanción |
| [08/12, 6](evals/results/2026-12-08T1123.md) | 2 × 5 | "No hacer nada", solo en denuncias; citas con su plazo | ⚠️ Un término sin explicar |
| [08/12, final](evals/results/2026-12-08T1125.md) | 28 × 3 | Prompt: los canales no nombran recursos | ✅ Todos los objetivos |

Faltan seis rondas del ajuste final: una cortada por falta de crédito y cinco intermedias. Sus resultados se borraron ([#90](../../pull/90)). Ahora una regla del proyecto lo prohíbe.

## Lo que encontraron las cartas reales

- **DNI enmascarado:** las notificaciones lo imprimen con asteriscos (`***1234**`) y hubo que añadir ese formato a las reglas ([#27](../../pull/27)).
- **Expediente sin etiqueta:** el número se repetía en el asunto sin la palabra "expediente". Ahora, un valor detectado se oculta en toda la carta ([#27](../../pull/27)).
- **Código de verificación en vertical:** el del margen se extraía al revés y escapaba a la anonimización. Ahora se descarta el texto girado ([#36](../../pull/36)).
- **Escaneo con texto invisible:** Adobe Scan añade una capa de OCR, así que el PDF parece tener texto, pero es casi ilegible. Se detecta y se rechaza ([#31](../../pull/31)).
- **Más fugas al ampliar el corpus:** las cartas nuevas, públicas y sintéticas, destaparon referencias de pago, claves de liquidación y nombres tras "Recurrente:" o "Deudor:" ([#80](../../pull/80)).

## Cómo se ha construido

Con Claude Code y un [método de trabajo](docs/metodo-de-trabajo.md) de siete fases, del descubrimiento al cierre. Cada fase deja un documento o un resultado en el repo.

- **Una issue cada vez, con su PR.** Claude Code propone un plan y no implementa nada hasta que se aprueba. Las ideas nuevas van a issues `v2`.
- **Un [subagente revisor](.claude/agents/reviewer.md)** compara los cambios con la issue y las reglas del proyecto. Encontró, por ejemplo, formatos de DNI e IBAN que escapaban a la anonimización ([#27](../../pull/27)) y una limpieza de encabezados que podía borrar importes ([#31](../../pull/31)).
- **[Hooks](.claude/settings.json):** ruff revisa cada fichero Python editado. Si los tests fallan al terminar, Claude tiene que volver a intentarlo.
- **Reglas en [CLAUDE.md](CLAUDE.md):** nada llega al modelo sin anonimizar y, ante la duda, el veredicto nunca es "no". Tampoco se gasta en la API sin un permiso que indique cartas, ejecuciones y presupuesto.
- **Caché del prompt:** con la caché caliente, el coste medio por carta bajó un 55 %, de 0,033 $ a 0,015 $, en 8 cartas con el mismo prompt. Con el prompt final, más largo, la bajada es del 51 %. Una carta suelta sale algo más cara que sin caché ([#90](../../pull/90)).

## Decisiones

- **[Python, FastAPI y HTMX](docs/adr/001-python-fastapi-htmx.md):** el valor está en el pipeline y las evaluaciones, no en una interfaz compleja.
- **[Dos modelos de Claude con salida estructurada](docs/adr/002-llm-claude-salida-estructurada.md):** uno pequeño para clasificar y otro intermedio para extraer.
- **[Anonimización local](docs/adr/003-anonimizacion-local.md):** si lo hiciera el propio modelo, los datos ya habrían salido del servidor.
- **[Citas verificadas por código](docs/adr/004-verificacion-de-citas.md), con [coincidencia exacta](docs/adr/006-verificacion-exacta-de-citas.md):** una coincidencia aproximada podría dar por buenos "30 días" donde la carta dice "20 días".
- **[Sin despliegue público en la v1](docs/adr/005-despliegue.md):** evita pagar un servidor y la API de cada visita.
- **[Sin temperatura](docs/adr/007-sin-temperatura-effort.md):** los modelos actuales no la admiten, así que la variabilidad se mide repitiendo cada carta.

## Limitaciones

**Del producto**
- La verificación garantiza que la cita existe en la carta, no que el modelo la haya interpretado bien.
- La anonimización puede fallar, sobre todo con nombres o direcciones escritos de forma poco habitual. El control final solo busca identificadores con formato reconocible, como un DNI o una matrícula.
- Solo admite sanciones de tráfico en castellano, como PDF con texto o texto pegado. No lee fotos ni documentos escaneados.
- Muestra los plazos como los expresa la carta; no calcula la fecha límite.
- Una cifra puede aparecer en la frase del veredicto o en «Qué es esta carta» sin una cita propia. El código comprueba que la cifra está en la carta, pero no que corresponda al dato que se menciona ([#54](https://github.com/CarlosRusoGarciaNavas/carta-clara/issues/54)).

**De la investigación previa** ([Descubrimiento](docs/00-descubrimiento.md))
- El problema se validó directamente con una sola persona, el autor del proyecto, así que puede haber sesgo.
- No se ha hablado con autónomos, personas mayores ni extranjeros residentes. Lo que se sabe de ellos viene de fuentes secundarias.
- No se ha comprobado si la gente compartiría cartas con sus datos personales.

Lo previsto para más adelante está en las [issues `v2`](../../issues?q=is%3Aissue+is%3Aopen+label%3Av2).

## Lecciones aprendidas

- **Evaluar pronto y repitiendo.** Probar a mano daba resultados correctos; las evaluaciones con varias ejecuciones por carta destaparon fallos intermitentes, como opciones de pago que desaparecían en una de cada tres ejecuciones o un recurso futuro presentado como tarea pendiente. Sin temperatura, una ejecución buena no prueba nada.
- **Lo crítico se garantiza por código, no por prompt.** Cuando el modelo repetía un error (un emisor deducido de una dirección, un recurso duplicado como opción, una opción que no correspondía al tipo de carta), una instrucción más en el prompt reducía el fallo pero no lo eliminaba. Una regla en el código, con su test, sí.
- **Los datos reales encuentran lo que los tests no.** Las cartas reales y el corpus ampliado destaparon fugas de privacidad que ningún test cubría: un DNI enmascarado, un expediente sin etiqueta, un código de validación escrito en vertical en el margen del PDF.
- **Una verificación aproximada no verifica.** La primera versión comparaba citas con un umbral de similitud del 95 %, que habría dado por buenos "30 días" donde la carta decía "20". Se cambió por coincidencia exacta tras normalizar ([ADR 006](docs/adr/006-verificacion-exacta-de-citas.md)).
- **Evaluar cuesta más que usar.** Una carta cuesta céntimos, pero una evaluación multiplica cartas × ejecuciones × rondas. Iterar solo con las cartas que fallan, la caché del prompt (−51 % por carta) y un presupuesto explícito por tarea mantienen el coste bajo control.
- **Las reglas de un agente se escriben en el repo.** Las restricciones críticas (como no lanzar evaluaciones sin permiso y con presupuesto) van en `CLAUDE.md`, que el agente lee siempre, no solo en las instrucciones de una sesión. Y cada plan y cada PR los revisa alguien distinto de quien escribe el código, que es lo que detectó los errores de diseño más importantes.

## Documentación

- [Descubrimiento](docs/00-descubrimiento.md): el problema, las alternativas y la validación
- [PRD](docs/01-prd.md): qué entra en la v1 y qué no
- [Arquitectura](docs/02-arquitectura.md) y [decisiones (ADR)](docs/adr/)
- [Operación](docs/03-operacion.md): Docker, límites, gasto y logs
- [Evaluaciones](evals/README.md): corpus, formato y métricas
- [Método de trabajo](docs/metodo-de-trabajo.md): fases, uso de la IA y definición de terminado

## Aviso

Carta Clara no ofrece asesoramiento legal. Ante cualquier duda, consulta con el organismo que emite la carta.

## Licencia

Carta Clara se publica con licencia [MIT](LICENSE). Hay material de terceros con sus propias condiciones:

- **HTMX 2.0.4**, incluido en `src/carta_clara/web/static/`, tiene licencia [0BSD](https://github.com/bigskysoftware/htmx/blob/v2.0.4/LICENSE), compatible con la MIT.
- **Las fuentes Inter y Space Grotesk**, incluidas en `src/carta_clara/web/static/fonts/`, tienen licencia SIL OFL 1.1; el texto está en la misma carpeta.
- **El modelo de spaCy `es_core_news_md`** tiene licencia GPL 3.0. No está en el repo: se descarga al instalar las dependencias y queda dentro de la imagen Docker. Si distribuyes esa imagen, ten en cuenta las condiciones de la GPL.
- **Los textos de cartas e impresos de las administraciones** en `evals/corpus/` no son obra del autor, y la licencia MIT no los cubre.
