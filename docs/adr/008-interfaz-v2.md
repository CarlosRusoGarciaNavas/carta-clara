# ADR 008 — Interfaz v2: CSS propio, fuentes locales y JavaScript mínimo

- Estado: aceptado (2026-12-08)
- Amplía: ADR 001 (se mantiene FastAPI + Jinja + HTMX).

## Contexto
La v2 rediseña la interfaz para que sea más cuidada y atractiva sin perder claridad ni el aire institucional (#100). El diseño está aprobado y se describe en `docs/diseno-v2.md`, con las maquetas de referencia en `docs/diseno/maquetas/`.

El rediseño tiene que respetar lo que ya garantiza la v1:
- la `Content-Security-Policy` actual, sin recursos de terceros ni código o estilos en línea;
- el formulario funciona sin JavaScript;
- no se guarda nada en el servidor.

## Decisión
- **Sin framework ni compilación.** Se mantienen Jinja y HTMX 2.0.4 (incluido en el repo). No hay Node, npm ni paso de *build*.
- **CSS propio** en `static/style.css`, organizado con variables CSS: colores, tipografía, espaciado, radios y duraciones. Los nombres siguen `docs/diseno-v2.md`. Incluye una hoja `@media print` para imprimir el resultado.
- **Fuentes servidas por la app.** Inter y Space Grotesk se incluyen en `static/fonts/` (formato WOFF2, licencia SIL OFL, con su licencia al lado). Las citas usan la serif del sistema (Georgia). No se carga nada de Google Fonts: ningún tercero ve la visita. La CSP añade solo `font-src 'self'`.
- **JavaScript sin librerías**, en ficheros propios, para lo que HTMX no cubre: arrastrar y soltar el PDF, copiar el resumen, abrir el panel «Ver en la carta» y la cuenta atrás de los plazos (ADR 009). Todo es mejora progresiva: sin JavaScript, la página sigue funcionando.
- **HTML nativo** siempre que se pueda: `<details>` para las citas, `<dialog>` para el panel de la carta, `<input type="file">` como alternativa a arrastrar.
- **Movimiento con CSS** y la View Transitions API (`hx-swap="… transition:true"`). Sin librerías de animación. Con `prefers-reduced-motion: reduce` no hay animaciones.
- **Sin estilos en línea.** La CSP lo impide. Los retardos en cascada se hacen con `:nth-child`, no con `style="--i: …"`.
- **Pantalla de espera orientativa.** Una sola petición HTTP no informa del progreso del pipeline. Los pasos de «Analizando tu carta» avanzan por tiempo, con un texto que no afirma qué paso está en curso. Se descarta añadir SSE o WebSockets solo para esto.
- **Carta de ejemplo con respuesta precalculada (#69).** Es una carta inventada, de un ayuntamiento ficticio. Su explicación se escribe a mano, se guarda en el repo y se valida con `verify.py` en un test. No llama a la API.
- **Arrastrar el PDF sin vista previa del texto (#70).** Mostrar el texto extraído obligaría a devolver texto sin anonimizar o a añadir un lector de PDF en el cliente. En su lugar, tras soltar el archivo se muestra su nombre y tamaño. Los PDF escaneados ya tienen su propia pantalla de error, y el texto anonimizado se puede ver después en «Ver en la carta».

## Alternativas descartadas
- **React o Angular con FastAPI como API JSON:** dos aplicaciones, Node, CORS y duplicar modelos, para pantallas que son documentos con poca interacción.
- **Tailwind (ejecutable independiente):** escribir es más rápido, pero añade un paso de compilación y llena el HTML de clases para solo 4 o 5 pantallas.
- **Streamlit o Gradio:** no permiten el diseño aprobado.
- **Alpine.js:** una dependencia más para muy poco código.

## Consecuencias
- (+) El despliegue no cambia y la superficie de ataque tampoco: sin terceros, sin CDN y la misma CSP más `font-src 'self'`.
- (+) Para un portfolio de AI Engineer, el frontend queda sencillo y bien justificado, y el foco sigue en el pipeline.
- (−) Las interacciones más complejas exigen escribir JavaScript a mano. Si la interfaz creciera mucho, habría que revisar esta decisión.
- (−) La pantalla de espera no refleja el progreso real del pipeline.
