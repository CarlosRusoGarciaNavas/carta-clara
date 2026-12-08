# Método de trabajo — Proyectos GitHub

Método común para todos los proyectos de portfolio. Objetivo: terminar proyectos pequeños, bien hechos, pasando por todas las fases y aprovechando la IA al máximo.

## Principios

1. **Terminar antes que ampliar.** Un proyecto pequeño publicado vale más que uno grande a medias.
2. **El contexto vive en el repo, no en los chats.** Specs, decisiones y convenciones se escriben en ficheros versionados que Claude Code lee directamente.
3. **Problema primero, tecnología después.** El stack se elige por proyecto, según lo que mejor resuelva el problema.
4. **La IA dentro del producto y en el proceso.** El proyecto debe demostrar AI Engineering (LLM en el producto + evaluaciones) y un flujo de desarrollo apoyado en IA.

## Organización del trabajo

- **Chat del proyecto (Claude, en claude.ai)**: capa de producto y arquitectura. Descubrimiento, PRD, decisiones de diseño, revisión de los planes y de las PR.
- **Claude Code**: capa de ejecución. Trabaja sobre issues de GitHub y documentos del repo, no sobre prompts copiados a mano. Una sesión limpia por issue.

## Fases y entregables

| Fase | Pregunta | Entregable (en el repo) |
|---|---|---|
| 1. Descubrimiento | ¿Qué problema, para quién, existe ya algo? | `docs/00-descubrimiento.md` |
| 2. Definición | ¿Qué entra en la v1 y qué NO? | `docs/01-prd.md` (1 página, con sección "Fuera de alcance") |
| 3. Diseño | ¿Cómo se construye? | `docs/02-arquitectura.md` + `docs/adr/NNN-*.md` |
| 4. Planificación | ¿En qué pasos? | Issues de GitHub + milestone `v1` |
| 5. Implementación | Construir | PRs pequeñas, una issue cada vez, con tests |
| 6. Calidad y despliegue | ¿Funciona y se puede usar? | CI, evals de IA, despliegue o ejecución con un comando, demo |
| 7. Cierre | ¿Qué aprendí? | README final con "lecciones aprendidas", GIF/vídeo. La retrospectiva es personal y no va en el repo |

## Uso de la IA por fase

- **Descubrimiento/definición**: investigación web, contraste de competidores, redacción del PRD con Claude.
- **Diseño**: Claude propone alternativas y trade-offs; las decisiones se registran como ADR.
- **Planificación**: Claude descompone el PRD en issues con criterios de aceptación.
- **Implementación**: Claude Code en *plan mode* lee la issue → propone plan → se revisa → implementa. `CLAUDE.md` con convenciones; comandos propios para tareas repetidas; hooks para lint/tests.
- **Calidad**: subagente revisor sobre cada PR; evaluaciones automáticas del componente de IA.

## Reglas anti-iteración

- Toda idea nueva durante el desarrollo → **issue con etiqueta `v2`**. No se toca hasta publicar la v1.
- Si no está en el PRD, no existe para la v1.
- El PRD solo se modifica para **recortar** alcance, nunca para ampliarlo durante la v1.

## Definición de terminado (v1)

- [ ] Todas las issues del milestone `v1` cerradas
- [ ] Tests pasando en CI
- [ ] Evaluaciones de IA con resultados publicados en el README
- [ ] Desplegado y accesible públicamente (o ejecutable con un comando)
- [ ] README con: problema, demo (GIF/vídeo), arquitectura, cómo ejecutarlo, decisiones, limitaciones y lecciones aprendidas

La retrospectiva es personal: no va en el repo ni forma parte de esta checklist.

## Estructura base del repo

```
/
├── CLAUDE.md            # contexto para Claude Code: stack, comandos, convenciones, límites
├── README.md
├── docs/
│   ├── 00-descubrimiento.md
│   ├── 01-prd.md
│   ├── 02-arquitectura.md
│   └── adr/
├── evals/               # casos de prueba y resultados del componente de IA
└── .claude/             # comandos, subagentes y hooks del proyecto
```
