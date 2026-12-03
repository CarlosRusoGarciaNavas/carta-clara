# Anonimización (1/2): reglas para identificadores y control de seguridad
Labels: pipeline, privacidad
---
## Objetivo
Eliminar los identificadores con formato antes de cualquier llamada externa (ADR 003).

## Tareas
- Regex para: DNI, NIE, matrícula (actual y antigua), IBAN, email, teléfono, código postal, nº de expediente, código de validación/CSV, pares usuario/contraseña.
- Sustitución por marcadores numerados y consistentes (`[DNI_1]`, `[MATRICULA_1]`…).
- `assert_clean(text)`: vuelve a pasar las regex y lanza `PiiLeakDetected` si queda algo.
- Las reglas no deben borrar datos útiles del organismo (teléfono o email de atención al ciudadano, direcciones de la sede) cuando se puedan distinguir; documentar los casos dudosos.

## Criterios de aceptación
- [ ] Tests con ejemplos positivos y negativos para cada tipo de identificador.
- [ ] Test con el texto de una carta tipo (sin datos reales) donde no queda ningún identificador.
- [ ] `assert_clean` falla si se le pasa texto con un DNI.

## Depende de
#3
