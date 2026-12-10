# Diseño de la interfaz v2

Diseño aprobado el 2026-12-08 para la #100. Las decisiones técnicas están en el ADR 008 y la cuenta atrás de plazos en el ADR 009.

Las maquetas de referencia están en `docs/diseno/maquetas/`. Son HTML estático hecho en una herramienta de diseño y **no se sirven**: los estilos van en línea solo para la maqueta. Al implementar, todo pasa a clases en `static/style.css`, porque la CSP no permite estilos en línea. Los textos de las maquetas son de ejemplo; en la app salen de la explicación verificada.

## Principios
- **Sencillo, claro e institucional.** Fondos blancos y gris frío, un solo color de acento y nada de degradados llamativos ni emojis.
- **El veredicto, primero.** Es lo más grande de la pantalla y lleva su color.
- **Los colores de veredicto solo se usan para el veredicto y sus avisos.** Nunca son decorativos.
- **Ninguna opción se destaca sobre las demás.** Destacar una sería recomendarla, y eso es asesoramiento legal.
- **Lo que dice la carta se distingue de lo que dice Carta Clara.** Las citas van en serif y siempre literales.

## Estilos

### Colores
| Variable | Valor | Uso |
|---|---|---|
| `--tinta` | `#0F1B2D` | Texto principal |
| `--texto-2` | `#3A4A63` | Texto secundario |
| `--texto-3` | `#55647D` | Texto suave y notas |
| `--texto-inverso` | `#C5CFE0` | Texto secundario sobre fondo `--tinta` |
| `--borde` | `#E3E8F0` | Bordes de tarjetas |
| `--borde-fuerte` | `#C9D3E3` | Bordes de botones secundarios |
| `--borde-campo` | `#7A89A3` | Borde de los campos (WCAG AA pide 3:1 para reconocer un campo) |
| `--fondo` | `#F4F6FB` | Fondo de página en el resultado |
| `--acento` | `#2445C8` | Botón principal, enlaces y foco |
| `--acento-fuerte` | `#1A3399` | Enlaces y botón principal al pasar el ratón |
| `--acento-suave` | `#E6EBFC` | Fondos de etiquetas de acento |
| `--si` / `--si-fondo` / `--si-texto` | `#B45309` / `#FFF4E5` / `#7A3A05` | Veredicto «Sí, tienes que hacer algo» |
| `--no` / `--no-fondo` / `--no-texto` | `#1F7A4D` / `#E8F5EE` / `#145236` | Veredicto «No tienes que hacer nada» |
| `--revisar` / `--revisar-fondo` / `--revisar-texto` | `#475569` / `#EEF1F6` / `#1E293B` | Veredicto «Revisa la carta» |
| `--vencido` / `--vencido-fondo` / `--vencido-texto` | `#B42318` / `#FDECEC` / `#8C1D13` | Plazo vencido |

Todo el texto cumple el contraste WCAG AA (4,5:1) sobre su fondo. No se usan grises más claros que `--texto-3` para texto.

### Tipografía
| Uso | Fuente | Escritorio / móvil |
|---|---|---|
| Título del inicio | Space Grotesk 700 | 56 / 34 px |
| Veredicto | Space Grotesk 700 | 40 / 26 px |
| Título de sección | Space Grotesk 700 | 26 / 21 px |
| Título de tarjeta | Space Grotesk 600 | 20 / 17 px |
| Texto principal | Inter 400 | 17 / 16 px, interlineado 1,6 |
| Texto secundario | Inter 400–600 | 14 / 13 px |
| Cita de la carta | Georgia (serif del sistema) | 15 / 14 px |

### Espacio y formas
- Escala de espacio: 4 · 8 · 12 · 16 · 24 · 32 · 48 · 72 px.
- Ancho máximo: 1200 px en el inicio y 1040 px en el resultado.
- Radios: veredicto 20 px, tarjetas 16 px, botones y campos 12 px, etiquetas completamente redondeadas.
- Sombra solo en las tarjetas flotantes (formulario y espera). El resto de tarjetas lleva solo borde.
- Punto de corte móvil: 640 px.

## Componentes
- **Botones.** Principal (uno por pantalla, fondo de acento), secundario (borde), enlace y ocupado (con giro y sin atenuar, para que el texto se siga leyendo). Altura mínima 48 px, o 44 px en botones pequeños. Foco visible con un anillo de 3 px.
- **Etiquetas de plazo.** El plazo se muestra literal, tal como lo escribe la carta (regla 3 de `CLAUDE.md`): sin reescribirlo como «Hasta el dd/mm/aaaa» ni pasarlo a minúsculas («Plazo: VEINTE DIAS NATURALES», «Fecha límite: 23/05/2026»). Si el plazo verificado de una opción contiene una sola fecha exacta tras una expresión de límite (ADR 009), `deadlines.js` añade al lado los días que quedan: en gris con más de 7, en ámbar con 7 o menos («Vence hoy» el último día) y en rojo «Venció el …». También añade el botón «Añadir al calendario» (`.ics` generado en el navegador), salvo si el plazo ya ha vencido. Sin JavaScript, en los recursos o en la carta de ejemplo, solo se ve el plazo literal.
- **Otras etiquetas:** «Obligatorio si …» en ámbar y «Opcional» en gris.
- **Cita.** Un `<details>` con el resumen «Lo que dice la carta»; dentro, la cita literal en serif con un borde izquierdo y el enlace «Ver en la carta →». Los datos personales sustituidos se ven como etiquetas grises (`NOMBRE_1`).
- **Tarjeta de opción.** Número, texto de la opción, etiquetas de plazo y cita. Todas con el mismo estilo; «No hacer nada» con borde discontinuo.
- **Aviso fijo.** «Comprueba siempre las fechas e importes en la carta original. Carta Clara no ofrece asesoramiento legal.» Va al final de cada resultado.

## Pantallas
Maqueta entre paréntesis.

1. **Inicio** (`Main.dc.html`, `Movil-Inicio.dc.html`)
   - Cabecera con el logo y los enlaces «Cómo funciona», «Privacidad» y «Código».
   - Bloque principal: el título «¿Tienes que hacer algo con esta carta?», tres garantías y, a la derecha, la tarjeta del formulario: zona para arrastrar el PDF, separador «o pega el texto», área de texto, botón «Explicar mi carta», enlace a la carta de ejemplo y nota de privacidad.
   - «De la carta a la respuesta»: un fragmento de carta con frases resaltadas y el resultado al que dan lugar. Es una ilustración fija hecha con HTML, no se genera.
   - «Cómo funciona» en 3 pasos, el bloque oscuro «Comprobado, no supuesto» y el pie con el aviso legal.
   - En móvil, la zona de arrastre se convierte en el botón «Elegir el PDF».
2. **Analizando** (`Cargando.dc.html`): una tarjeta con una barra indeterminada y los pasos del pipeline, que avanzan por tiempo (ADR 008). Debajo: «No cierres esta ventana. No guardamos ni la carta ni la respuesta.» Cambios respecto a la maqueta:
   - los pasos van en infinitivo («Leer la carta») y se avisa de que el avance es orientativo, para no afirmar qué paso está en curso;
   - los pasos anteriores llevan un círculo de acento, no una marca verde: el verde es del veredicto y la marca daría el paso por hecho;
   - el pulso afecta solo al círculo, para que el texto mantenga el contraste.
3. **Resultado «sí»** (`Resultado-si.dc.html`, `Movil-Resultado.dc.html`), en este orden:
   - veredicto con su cita y los botones «Copiar resumen» e «Imprimir»;
   - datos clave: importe y puntos, solo si existen;
   - «Qué es esta carta»;
   - «Qué puedes hacer: elige una», con las opciones;
   - «Dónde hacerlo»;
   - recursos, si los hay;
   - aviso fijo.

   En móvil, el veredicto queda fijo arriba al hacer scroll.
4. **Resultado «no»** (`Resultado-no.dc.html`): el veredicto en verde y «Qué es esta carta». Los recursos van bajo «Si aun así quieres recurrir», marcados como opcionales.
5. **Resultado «revisar»** (`Resultado-revisar.dc.html`): el veredicto en gris, «Lo que sí sabemos» (tipo de carta y emisor, de la clasificación), «Lo que no hemos podido confirmar» con un texto genérico, sin mostrar nada descartado, y tres pasos fijos de qué hacer.
6. **No podemos leer esta carta** (`Error-no-compatible.dc.html`): para PDF escaneados y para cartas no soportadas, cada una con su texto. Botones «Probar con otro archivo» y «Pegar el texto».
7. **Ver en la carta** (`Ver-en-la-carta.dc.html`): un `<dialog>` lateral con el texto **anonimizado** de la carta y la cita resaltada. Arriba, una franja que confirma que la frase se ha encontrado en la carta.
8. **Componentes y estilos** (`Componentes.dc.html`): referencia visual de todo lo anterior.

## Del diseño a los datos
El diseño se adapta a lo que ya devuelve el pipeline (`schemas.py`). No hay cambios en el pipeline ni en los prompts.

| En la maqueta | En los datos |
|---|---|
| Título y texto de cada opción | `Option.description`. No hay un título aparte, así que la tarjeta muestra el texto como cuerpo. Un título corto es otra issue (pipeline). |
| Etiqueta de plazo | `Option.deadline_text` |
| «Obligatorio si …» | No se muestra todavía: necesita un campo del esquema, con su condición en la cita de la opción (#112). No se deduce. |
| Importe y descuento | `Explanation.amount`. El descuento solo aparece si está en una opción (ver #91). |
| «Primera fecha límite» | **No se muestra:** no existe como dato y deducirla sería calcular. |
| Puntos | `Explanation.points` |
| Dónde hacerlo | `Explanation.where` |
| Recursos | `Explanation.appeals`, siempre con la etiqueta «Opcional» |
| «Lo que sí sabemos» (revisar) | `Classification.document_type` e `issuer` |

## Movimiento
| Dónde | Efecto | Duración |
|---|---|---|
| Formulario → resultado | Fundido con View Transitions, desde la pantalla de espera: se mantiene hasta que el resultado está en su sitio, para que no asome el formulario | 250 ms |
| Tarjetas de opción | Entrada en cascada: suben 12 px y aparecen | 400 ms, +80 ms por tarjeta (`:nth-child`) |
| Icono del veredicto | Trazo dibujado | 500 ms |
| Analizando | Paso activo con giro; los siguientes con pulso suave | Continuo |
| Ver en la carta | Entra desde la derecha y resalta la frase | 350 ms + 1,2 s |
| Zona de arrastre | Borde sólido y fondo más intenso al arrastrar encima | 150 ms |
| Inicio, «De la carta a la respuesta» | La carta aparece, sus frases se resaltan con un barrido y entra el resultado en cascada. Empieza cuando la figura se ve en pantalla | 400 ms + barrido de 600 ms; termina en 1,1 s |

Ninguna animación puntual dura más de 1,2 s, y el texto del veredicto nunca se anima. Con `prefers-reduced-motion: reduce`, todo se muestra sin animación.
