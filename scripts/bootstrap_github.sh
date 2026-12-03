#!/usr/bin/env bash
# Crea etiquetas, el milestone v1 y las issues de planning/v1-issues/ en un repo de GitHub
# usando la API REST (gh api).
# Uso: scripts/bootstrap_github.sh <usuario>/carta-clara [--dry-run]
# Requiere: gh autenticado. Ejecutar en un repo sin issues para que queden numeradas
# #1..#19 y coincidan las referencias "Depende de".
set -euo pipefail

REPO="${1:?Uso: scripts/bootstrap_github.sh <usuario>/carta-clara [--dry-run]}"
DRY_RUN="${2:-}"
DIR="$(cd "$(dirname "$0")/.." && pwd)/planning/v1-issues"

run() {
  if [[ "$DRY_RUN" == "--dry-run" ]]; then echo "[dry-run] $(printf '%q ' "$@")"; else "$@"; fi
}

labels=(
  "setup|0E8A16|Configuración del proyecto y tooling"
  "pipeline|1D76DB|Pasos del pipeline de explicación"
  "ia|5319E7|Llamadas al LLM y prompts"
  "privacidad|B60205|Datos personales y anonimización"
  "evals|FBCA04|Corpus y evaluaciones"
  "web|0052CC|Interfaz y API"
  "deploy|C2E0C6|Docker y despliegue"
  "docs|D4C5F9|Documentación"
  "v2|EDEDED|Fuera de la v1: no se toca hasta publicar la v1"
)
existing_labels=""
if [[ "$DRY_RUN" != "--dry-run" ]]; then
  existing_labels="$(gh api "repos/$REPO/labels?per_page=100" --jq '.[].name')"
fi
for l in "${labels[@]}"; do
  IFS='|' read -r name color desc <<<"$l"
  if grep -qx "$name" <<<"$existing_labels"; then
    run gh api -X PATCH "repos/$REPO/labels/$name" -f color="$color" -f description="$desc" --silent
  else
    run gh api "repos/$REPO/labels" -f name="$name" -f color="$color" -f description="$desc" --silent
  fi
done

if [[ "$DRY_RUN" == "--dry-run" ]]; then
  milestone=1
else
  milestone="$(gh api "repos/$REPO/milestones?state=all" --jq '.[] | select(.title=="v1") | .number')"
  if [[ -z "$milestone" ]]; then
    milestone="$(gh api "repos/$REPO/milestones" -f title=v1 \
      -f description="Primera versión publicable de Carta Clara (ver docs/01-prd.md)" --jq .number)"
  fi
fi

for f in "$DIR"/*.md; do
  title="$(sed -n '1s/^# //p' "$f")"
  label_args=()
  IFS=',' read -ra ls <<<"$(sed -n 's/^Labels: //p' "$f" | head -1 | tr -d ' ')"
  for l in "${ls[@]}"; do label_args+=(-f "labels[]=$l"); done
  body="$(sed '1,/^---$/d' "$f")"
  run gh api "repos/$REPO/issues" -f title="$title" -f body="$body" -F milestone="$milestone" \
    "${label_args[@]}" --jq '"#\(.number) \(.title)"'
done

echo "Listo. Puedes borrar planning/ cuando las issues estén creadas."
