#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPDIR="$ROOT/build/AppDir"
TOOLS="$ROOT/build/tools"
OUT="$ROOT/VideoSorter-x86_64.AppImage"
TOOL_URL="https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage"

echo "==> Comprobando dependencias de compilación"
python3 - <<'PY'
import sys
try:
    import PySide6  # noqa: F401
    import shiboken6  # noqa: F401
    from PIL import Image  # noqa: F401
except ImportError as exc:
    sys.exit(
        f"Falta una dependencia para compilar: {exc}\n"
        "Instala PySide6, shiboken6 y Pillow con el gestor de paquetes de tu sistema."
    )
PY

PY_TAG="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"

echo "==> Preparando AppDir (Python $PY_TAG)"
rm -rf "$APPDIR"
mkdir -p \
  "$APPDIR/usr/share/video-sorter/vendor/py$PY_TAG" \
  "$APPDIR/usr/bin" \
  "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/metainfo" \
  "$APPDIR/usr/share/icons/hicolor/256x256/apps"

cp "$ROOT/video_sorter.py" "$APPDIR/usr/share/video-sorter/"
find "$APPDIR" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$APPDIR" -type f -name '*.py[co]' -delete

echo "==> Incluyendo PySide6 y shiboken6 en el AppImage"
python3 - "$APPDIR/usr/share/video-sorter/vendor/py$PY_TAG" <<'PY'
import shutil
import sys
from pathlib import Path

import PySide6
import shiboken6

vendor = Path(sys.argv[1])
for module in (PySide6, shiboken6):
    source = Path(module.__file__).resolve().parent
    destination = vendor / source.name
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyi"),
    )
PY

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
unset PYTHONHOME

PYTHON_BIN="${PYTHON:-python3}"
PY_TAG="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"
VENDOR="$HERE/usr/share/video-sorter/vendor/py$PY_TAG"
ORIGINAL_PYTHONPATH="${PYTHONPATH:-}"

# Usa el PySide6 empaquetado solo si su ABI (versión de Python) y sus
# bibliotecas Qt son compatibles con este equipo. Si no, recurre al del sistema.
if [ -n "$PY_TAG" ] && [ -d "$VENDOR" ] && \
   "$PYTHON_BIN" -c "import sys; sys.path.insert(0, '$VENDOR'); from PySide6 import QtCore" >/dev/null 2>&1; then
    export PYTHONPATH="$VENDOR${ORIGINAL_PYTHONPATH:+:$ORIGINAL_PYTHONPATH}"
else
    export PYTHONPATH="$ORIGINAL_PYTHONPATH"
fi

exec "$PYTHON_BIN" "$HERE/usr/share/video-sorter/video_sorter.py" "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/usr/bin/videosorter" <<'EOF'
#!/bin/sh
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
exec "$HERE/AppRun" "$@"
EOF
chmod +x "$APPDIR/usr/bin/videosorter"

cat > "$APPDIR/usr/share/applications/io.github.arnaldo.VideoSorter.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Video Sorter
GenericName=Clasificador de vídeos e imágenes
Comment=Visualiza y clasifica vídeos e imágenes en carpetas destino
Exec=videosorter
Icon=videosorter
Terminal=false
Categories=AudioVideo;
StartupNotify=true
EOF

cat > "$APPDIR/usr/share/metainfo/io.github.arnaldo.VideoSorter.appdata.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>io.github.arnaldo.VideoSorter.desktop</id>
  <metadata_license>CC0-1.0</metadata_license>
  <name>Video Sorter</name>
  <summary>Visualiza y clasifica vídeos e imágenes en carpetas destino</summary>
  <url type="homepage">https://github.com/AppImage/AppImageKit</url>
  <description>
    <p>Selecciona una carpeta con vídeos e imágenes, visualízalos con el carrusel integrado y muévelos a una o varias carpetas destino con botones o atajos de teclado.</p>
    <p>Incluye deshacer, envío a la papelera del sistema y progreso real de copia al mover entre discos.</p>
  </description>
  <developer id="io.github.arnaldo">
    <name>Arnaldo Ruiz</name>
  </developer>
  <launchable type="desktop-id">io.github.arnaldo.VideoSorter.desktop</launchable>
  <content_rating type="oars-1.1"/>
  <releases>
    <release version="1.1.0" date="2026-12-05"/>
  </releases>
</component>
EOF

python3 - "$APPDIR/usr/share/icons/hicolor/256x256/apps/videosorter.png" <<'PY'
import sys
from PIL import Image, ImageDraw

size = 256
image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((16, 16, 240, 240), radius=44, fill=(22, 34, 54, 255))
draw.rounded_rectangle((42, 62, 214, 194), radius=20, fill=(245, 249, 255, 255))
# Flecha de reproducción
draw.polygon([(108, 94), (108, 162), (166, 128)], fill=(28, 96, 168, 255))
# Carrete de película
draw.rectangle((42, 62, 214, 82), fill=(28, 96, 168, 255))
draw.rectangle((42, 174, 214, 194), fill=(28, 96, 168, 255))
for x in (58, 178):
    for y in (68, 178):
        draw.ellipse((x, y, x + 10, y + 10), fill=(245, 249, 255, 255))
# Carpeta destino
draw.rounded_rectangle((162, 148, 228, 204), radius=10, fill=(250, 196, 64, 255))
image.save(sys.argv[1])
PY

ln -sf usr/share/icons/hicolor/256x256/apps/videosorter.png "$APPDIR/videosorter.png"
ln -sf usr/share/applications/io.github.arnaldo.VideoSorter.desktop "$APPDIR/io.github.arnaldo.VideoSorter.desktop"

echo "==> Obteniendo appimagetool"
mkdir -p "$TOOLS"
if [[ ! -x "$TOOLS/appimagetool" ]]; then
  if [[ -x "/home/aerc/Proyectos/DupClean/build/tools/appimagetool" ]]; then
    cp "/home/aerc/Proyectos/DupClean/build/tools/appimagetool" "$TOOLS/appimagetool"
    chmod +x "$TOOLS/appimagetool"
  elif [[ -x "/home/aerc/Proyectos/MusicTagger/build/tools/appimagetool" ]]; then
    cp "/home/aerc/Proyectos/MusicTagger/build/tools/appimagetool" "$TOOLS/appimagetool"
    chmod +x "$TOOLS/appimagetool"
  else
    curl -fL --retry 3 -o "$TOOLS/appimagetool" "$TOOL_URL"
    chmod +x "$TOOLS/appimagetool"
  fi
fi

echo "==> Generando AppImage"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOLS/appimagetool" "$APPDIR" "$OUT"
chmod +x "$OUT"
echo "Listo: $OUT"
