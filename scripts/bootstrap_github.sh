#!/usr/bin/env bash
# Crea etiquetas, el milestone v1 y las issues de planning/v1-issues/ en un repo de GitHub.
# Uso: scripts/bootstrap_github.sh <usuario>/carta-clara [--dry-run]
# Requiere: gh autenticado (gh auth login). Ejecutar en un repo recién creado para que
# las issues queden numeradas #1..#19 y coincidan las referencias "Depende de".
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
for l in "${labels[@]}"; do
  IFS='|' read -r name color desc <<<"$l"
  run gh label create "$name" --color "$color" --description "$desc" --repo "$REPO" --force
done

if [[ "$DRY_RUN" == "--dry-run" ]] || ! gh api "repos/$REPO/milestones?state=all" --jq '.[].title' | grep -qx 'v1'; then
  run gh api "repos/$REPO/milestones" -f title=v1 -f description="Primera versión publicable de Carta Clara (ver docs/01-prd.md)"
fi

for f in "$DIR"/*.md; do
  title="$(sed -n '1s/^# //p' "$f")"
  labels_csv="$(sed -n 's/^Labels: //p' "$f" | head -1 | tr -d ' ')"
  body="$(sed '1,/^---$/d' "$f")"
  run gh issue create --repo "$REPO" --title "$title" --label "$labels_csv" --milestone v1 --body "$body"
done

echo "Listo. Puedes borrar planning/ cuando las issues estén creadas."
