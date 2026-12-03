# ADR 003 — Anonimización local antes del LLM

- Estado: aceptado (2026-12-03)

## Contexto
Las cartas contienen nombre, DNI, dirección, matrícula, nº de expediente e incluso credenciales de acceso (caso 01). El PRD exige 0 fugas de datos personales al modelo.

## Decisión
- Anonimizar **en el propio servidor**, antes de cualquier llamada externa.
- Dos capas: **regex propias** para identificadores con formato (DNI/NIE, matrícula, CP, IBAN, email, teléfono, expediente, códigos de validación, usuario/contraseña) + **Presidio con spaCy en español** para nombres y direcciones.
- Sustitución por marcadores numerados; sin rehidratación.
- **Control de seguridad**: tras anonimizar se vuelven a pasar las regex; si detectan algo, no se llama al LLM.

## Alternativas descartadas
- Pedir al propio LLM que anonimice: los datos ya habrían salido.
- Solo regex: no detecta nombres ni direcciones libres.

## Consecuencias
- (+) Métrica de fugas medible y verificable por código.
- (−) Imagen Docker más pesada por el modelo de spaCy.
- (−) Falsos positivos (p. ej. nombres de calles del organismo) pueden borrar información útil → se mide en las evals.
