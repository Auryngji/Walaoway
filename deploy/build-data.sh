#!/usr/bin/env bash

set -euo pipefail

DEPLOY_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
DATA_ROOT="$DEPLOY_DIR/data"
CACHE_ROOT="$DATA_ROOT/cache"
REGION=${REGION:-asia/malaysia-singapore-brunei}

JAVA_IMAGE=eclipse-temurin:21-jre
PMTILES_IMAGE=protomaps/go-pmtiles:v1.31.2

[[ "$REGION" =~ ^[a-z0-9_-]+(/[a-z0-9_-]+)*$ ]] || { echo "Invalid REGION" >&2; exit 1; }

for command in curl docker md5sum python3; do
  command -v "$command" >/dev/null || { echo "Missing command: $command" >&2; exit 1; }
done

for image in "$JAVA_IMAGE" "$PMTILES_IMAGE"; do
  docker pull "$image"
done

mkdir -p "$DATA_ROOT/releases" "$CACHE_ROOT"
LOCK="$DATA_ROOT/.build-lock"
mkdir "$LOCK" 2>/dev/null || { echo "Another data build is running" >&2; exit 1; }
STAGING=$(mktemp -d "$DATA_ROOT/.build.XXXXXX")
cleanup() {
  rm -rf -- "$STAGING"
  rmdir "$LOCK"
}
trap cleanup EXIT

OUT="$STAGING/output"
WORK="$STAGING/work"
mkdir -p "$OUT/basemap/fonts" "$WORK"

download() {
  curl --fail --location --retry 3 --connect-timeout 15 --output "$2" "$1"
}

download_resume() {
  local url=$1 target=$2
  for attempt in {1..5}; do
    local resume=()
    [[ -s "$target" ]] && resume=(--continue-at -)
    if curl --fail --location --retry 5 --retry-all-errors --connect-timeout 15 \
      "${resume[@]}" --output "$target" "$url" && python3 -m zipfile -t "$target"; then
      return
    fi
    echo "Retrying interrupted download ($attempt/5)" >&2
  done
  return 1
}

verify_md5() {
  local expected
  expected=$(awk '{print $1}' "$2")
  [[ "$expected" =~ ^[a-fA-F0-9]{32}$ ]] || { echo "Invalid checksum: $2" >&2; exit 1; }
  printf '%s  %s\n' "$expected" "$1" | md5sum --check --status
}

echo "1/3 Download OpenStreetMap data"
PBF="$WORK/map.osm.pbf"
download "https://download.geofabrik.de/${REGION}-latest.osm.pbf" "$PBF"
download "https://download.geofabrik.de/${REGION}-latest.osm.pbf.md5" "$WORK/map.md5"
verify_md5 "$PBF" "$WORK/map.md5"

echo "2/3 Build vector map tiles"
download "https://github.com/onthegomap/planetiler/releases/download/v0.10.2/planetiler.jar" "$WORK/planetiler.jar"
WATER_POLYGONS="$CACHE_ROOT/water-polygons-split-3857.zip"
download_resume "https://osmdata.openstreetmap.de/download/water-polygons-split-3857.zip" "$WATER_POLYGONS"
docker run --rm \
  -e JAVA_TOOL_OPTIONS="-Xmx${PLANETILER_HEAP:-6g}" \
  -v "$WORK:/work" -v "$OUT/basemap:/output" -v "$CACHE_ROOT:/sources:ro" \
  "$JAVA_IMAGE" java -jar /work/planetiler.jar \
  --osm-path=/work/map.osm.pbf --water-polygons-path=/sources/water-polygons-split-3857.zip \
  --output=/output/tiles.pmtiles --download --force

echo "3/3 Prepare map style and fonts"
download "https://github.com/openmaptiles/fonts/releases/download/v2.0/noto-sans.zip" "$WORK/fonts.zip"
python3 -m zipfile -e "$WORK/fonts.zip" "$OUT/basemap/fonts"
download "https://raw.githubusercontent.com/openmaptiles/dark-matter-gl-style/v1.9/style.json" "$WORK/style.json"
STYLE_SOURCE="$WORK/style.json" STYLE_OUTPUT="$OUT/basemap/style.json" python3 - <<'PY'
import json
import os
from pathlib import Path

style = json.loads(Path(os.environ["STYLE_SOURCE"]).read_text())
style["sources"]["openmaptiles"] = {
    "type": "vector",
    "tiles": ["/basemap/tiles/{z}/{x}/{y}.mvt"],
    "minzoom": 0,
    "maxzoom": 14,
    "attribution": "© OpenMapTiles © OpenStreetMap contributors",
}
style["glyphs"] = "/basemap/fonts/{fontstack}/{range}.pbf"
style.pop("sprite", None)

for layer in style["layers"]:
    fonts = layer.get("layout", {}).get("text-font")
    if not fonts:
        continue
    joined = " ".join(fonts)
    if "Italic" in joined:
        layer["layout"]["text-font"] = ["Noto Sans Italic"]
    elif "Bold" in joined or "Black" in joined:
        layer["layout"]["text-font"] = ["Noto Sans Bold"]
    else:
        layer["layout"]["text-font"] = ["Noto Sans Regular"]

Path(os.environ["STYLE_OUTPUT"]).write_text(json.dumps(style, separators=(",", ":")))
PY

docker run --rm --network none -v "$OUT/basemap:/data:ro" "$PMTILES_IMAGE" \
  verify /data/tiles.pmtiles >/dev/null

RELEASE_ID=$(date -u +%Y%m%dT%H%M%SZ)
CURRENT="$DATA_ROOT/current"
if [[ -L "$CURRENT" ]]; then
  rm "$CURRENT"
elif [[ -d "$CURRENT" ]]; then
  mv "$CURRENT" "$DATA_ROOT/releases/$RELEASE_ID"
elif [[ -e "$CURRENT" ]]; then
  echo "Unexpected current data path" >&2
  exit 1
fi
mv "$OUT" "$CURRENT"

echo
echo "Data release ready: $RELEASE_ID"
echo "Start it with: docker compose -f deploy/compose.yaml up -d --force-recreate"
