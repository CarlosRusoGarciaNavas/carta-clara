# ADR 009 — Cuenta atrás y calendario solo para fechas exactas

- Estado: aceptado (2026-12-08)
- Matiza: la regla 3 de `CLAUDE.md` y el PRD («los plazos se muestran tal como los expresa la carta; no se calculan fechas»).

## Contexto
Las apps que explican cartas oficiales destacan los plazos y permiten añadirlos al calendario. En Carta Clara, una fecha equivocada puede hacer perder un plazo, así que la v1 prohíbe calcular fechas.

Hay dos tipos de plazo:
- **Fecha exacta escrita en la carta**, por ejemplo «Fecha límite: 15/03/2027». No hay que calcular cuándo termina: lo dice la carta.
- **Plazo relativo**, por ejemplo «VEINTE DIAS NATURALES». Su final depende de la fecha de notificación, de si los días son naturales o hábiles y de los festivos. Eso es la #94 y sigue fuera de alcance.

## Decisión
- Solo cuando el texto del plazo **verificado** de una **opción** contiene una fecha exacta en formato `dd/mm/aaaa` que la carta presenta como límite, la web muestra además:
  - los días que quedan hasta esa fecha, o «Venció el …» si ya ha pasado;
  - un botón «Añadir al calendario» que descarga un `.ics` con esa fecha.
- La fecha se extrae **por código** con una expresión regular sobre el `deadline_text` verificado, nunca con el LLM. Si hay más de una fecha o el formato no es exacto, no se muestra nada extra.
- La fecha solo cuenta si va **justo después de una expresión de límite**: «fecha límite» (o «fecha límite de pago»), «fecha de vencimiento», «hasta el», «antes del», «no más tarde del» o «vence el», con «día» o dos puntos opcionales y con tildes o sin ellas. Sin esa expresión no se muestra nada extra: en «20 días naturales desde el 01/03/2027» la fecha es el inicio del plazo, no su final.
- Solo en las **opciones**, nunca en los recursos. Un recurso es opcional y no debe parecer un plazo pendiente, ni siquiera con el veredicto «no» (error crítico del caso 02, `docs/corpus/casos-01-02.md`).
- Los días que quedan se calculan **en el navegador**, con la fecha del dispositivo. El servidor sigue sin saber cuándo se consulta.
- El `.ics` se genera en el navegador. No se guarda nada ni hay recordatorios en el servidor.
- El plazo se sigue mostrando siempre tal como lo dice la carta. La cuenta atrás es un añadido, nunca lo sustituye.
- Colores: gris con más de 7 días, ámbar con 7 días o menos, rojo si ha vencido.
- La carta de ejemplo no muestra cuenta atrás: sus fechas son inventadas.

## Alternativas descartadas
- **Calcular también los plazos relativos:** necesita la fecha de notificación y los festivos (#94).
- **Calcular en el servidor:** obligaría a fijar una zona horaria y no aporta nada frente al navegador.

## Consecuencias
- (+) La información más útil de la carta, cuánto tiempo queda, aparece sin inventar nada.
- (−) Si el reloj del dispositivo está mal, la cuenta atrás también. Por eso la fecha de la carta se muestra siempre al lado.
