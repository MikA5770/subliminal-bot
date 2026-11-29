#!/usr/bin/env bash
# Héberge les vidéos en pièces jointes de la release « videos » du dépôt, pour que Buffer les télécharge.
# Une pièce jointe peut faire jusqu'à 2 Go (une branche Git refuse tout fichier de plus de 100 Mo).
# Usage (depuis le dossier des vidéos) : bash bot/host.sh fichier1.mp4 fichier2.mp4 ...
# Affiche l'adresse de base : adresse d'une vidéo = base + nom du fichier.
# Besoin de GH_TOKEN et GH_REPO dans l'environnement.
set -euo pipefail
TAG=videos
KEEP=16  # nombre de fichiers gardés (les plus récents)

if ! gh release view "$TAG" >/dev/null 2>&1; then
  gh release create "$TAG" --title "Vidéos pour Buffer" --latest=false \
    --notes "Hébergement automatique des vidéos envoyées à Buffer. Seules les plus récentes sont gardées." >&2
fi
gh release upload "$TAG" "$@" --clobber >&2

gh release view "$TAG" --json assets --jq ".assets | sort_by(.createdAt) | reverse | .[$KEEP:][] | .name" |
  while read -r old; do gh release delete-asset "$TAG" "$old" -y >&2; done

BASE="https://github.com/$GH_REPO/releases/download/$TAG/"
for f in "$@"; do
  name=$(basename "$f")
  for i in $(seq 1 30); do curl -sfIL "$BASE$name" >/dev/null && break; sleep 10; done
done
echo "$BASE"
