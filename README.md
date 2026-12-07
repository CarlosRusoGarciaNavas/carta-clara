# Carta Clara

> ¿Te ha llegado una multa o una resolución y no sabes si tienes que hacer algo?
> Carta Clara te lo dice en una frase, y cada plazo e importe viene con la cita literal de tu carta.

🚧 **En desarrollo** — v1 centrada en sanciones de tráfico (ayuntamientos y DGT). Ver el [milestone v1](../../milestone/1).

## Qué la hace distinta

- **Veredicto primero**: "tienes que hacer algo" / "no tienes que hacer nada" / "revisa".
- **Explicación verificable**: ningún plazo, importe u obligación sin su cita literal, comprobada por código.
- **No inventa**: si la carta no dice algo, lo indica.
- **Privacidad**: los datos personales se eliminan antes de llamar al modelo y no se guarda nada.
- **Evaluaciones publicadas**: métricas de fidelidad sobre un corpus anotado a mano.

## Ejecutar con Docker

Necesitas Docker y una clave de la [API de Anthropic](https://platform.claude.com). Cada carta analizada consume saldo de esa clave.

```bash
docker build -t carta-clara .
docker run --rm -e ANTHROPIC_API_KEY=tu-clave -p 127.0.0.1:8000:8000 carta-clara
```

Abre <http://localhost:8000>. Más detalles en [Operación](docs/03-operacion.md#ejecutar-con-docker).

## Documentación

- [Descubrimiento](docs/00-descubrimiento.md)
- [PRD v1](docs/01-prd.md)
- [Arquitectura](docs/02-arquitectura.md) y [decisiones (ADR)](docs/adr/)
- [Operación](docs/03-operacion.md): Docker, límites, gasto y logs

## Aviso

Carta Clara no ofrece asesoramiento legal. Ante cualquier duda, consulta con el organismo que emite la carta.
