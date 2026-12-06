# Video Sorter

Clasificador de vídeos e imágenes con carrusel y visor/reproductor integrado.
Cargas una carpeta de origen, ves los vídeos o imágenes uno a uno y los mueves
a una o varias carpetas destino. Incluye AppImage listo para usar.

## Uso

```bash
./VideoSorter-x86_64.AppImage            # usa la última configuración guardada
./VideoSorter-x86_64.AppImage ~/Vídeos   # abre directamente una carpeta
```

- **Carpeta principal:** carpeta de donde se leen los vídeos e imágenes.
- **Carpetas destino:** botones a la derecha. Cada una muestra un atajo `[1]`–`[9]`.
- **Arrastrar y soltar:** puedes soltar una carpeta sobre la ventana para usarla
  como origen.
- **Volumen:** se guarda en la configuración.

### Atajos de teclado

| Atajo | Acción |
| --- | --- |
| `←` / `→` | Archivo anterior / siguiente (circular) |
| `Espacio` | Pausar / reproducir (vídeos e imágenes animadas) |
| `1`–`9` | Mover a la carpeta destino correspondiente |
| `Supr` | Enviar el archivo actual a la papelera del sistema |
| `Ctrl+Z` | Deshacer el último movimiento |

### Papelera

Se intenta, en este orden:

1. `send2trash` si está instalado.
2. `gio trash` (GLib/GIO, habitual en Linux).
3. Como último recurso, una carpeta `Papelera` junto al vídeo.

## Configuración

Se guarda en `~/.config/video-sorter-carousel/config.json`:

- carpeta de origen
- carpetas destino
- volumen

Si la carpeta de origen ya no existe, se ignora sin impedir el arranque.

## Comportamiento al mover

- Si origen y destino están en el mismo disco, el movimiento es atómico e
  instantáneo (`os.replace`).
- Si están en discos distintos, se copia por bloques con **progreso real** y se
  borra el origen solo al terminar correctamente.
- Si el nombre ya existe en el destino, se añade ` (1)`, ` (2)`, etc.
- Si la copia falla, se elimina el archivo parcial y el vídeo se recarga en la
  lista de origen.
- Al cerrar la ventana se cancelan las copias en curso antes de salir.

## Formatos

- **Vídeos:** `.mp4`, `.mkv`, `.webm`, `.avi`, `.mov`, `.m4v`, `.flv`, `.wmv`.
- **Imágenes:** `.jpg`, `.jpeg`, `.jfif`, `.png`, `.webp`, `.gif`, `.bmp`,
  `.tiff`, `.tif`, `.avif`, `.heic`, `.heif`, `.jxl`, `.svg`.

La reproducción de vídeo depende de los códecs que soporte Qt 6 Multimedia
(backend FFmpeg) en el sistema; los formatos adicionales de imagen (como
`.webp`, `.tiff`, `.avif` o `.heic`) dependen de los plugins de Qt en el sistema
(por ejemplo `qt6-imageformats`).

## Dependencias

### Ejecutar desde el código

- Python 3.10+
- PySide6 con Qt 6 Multimedia
- `send2trash` (opcional)

En Arch/Manjaro:

```bash
sudo pacman -S python-pyside6 qt6-multimedia python-send2trash
```

### Compilar el AppImage

- PySide6 y shiboken6 (se copian dentro del AppImage)
- Pillow (solo para generar el icono)
- `appimagetool` (el script lo reutiliza de DupClean/MusicTagger o lo descarga)

```bash
cd build
chmod +x build.sh
./build.sh
```

Genera `VideoSorter-x86_64.AppImage` en la raíz del proyecto. El script usa el
mismo método que MusicTagger/DupClean/JunkClean: Python del sistema y bibliotecas
Qt 6 del sistema, empaquetando solo los módulos Python de PySide6.

PySide6 se guarda en `vendor/py<versión>` (por ejemplo `py3.14`). `AppRun`
comprueba la versión de Python del equipo: si coincide y Qt es compatible, usa
el PySide6 empaquetado; si no, usa el PySide6 del sistema. Así el AppImage no
falla con un error de ABI al abrirse en un equipo con otra versión de Python.

> El AppImage necesita que el equipo tenga Qt 6 y sus plugins multimedia
> instalados (`qt6-base`, `qt6-multimedia`). No incluye GTK ni un Python propio.
> Si el equipo tiene otra versión de Python, también necesita PySide6 instalado.

## Mejoras respecto al script original

- Progreso de copia real en movimientos entre discos (antes solo 0 % → 100 %).
- Movimiento atómico cuando origen y destino están en el mismo disco.
- Limpieza del archivo parcial si falla una copia.
- Papelera con respaldo `send2trash` → `gio trash` → carpeta local.
- No reproduce automáticamente al cargar una carpeta; sí al navegar.
- Volumen ajustable y persistente.
- Arrastrar y soltar carpetas.
- Argumento de carpeta inicial y `--version`.
- Rutas normalizadas con `resolve()` y comparaciones de destino más seguras.
- Configuración tolerante a errores y guardado sin romper la aplicación.
- Deshacer protegido ante errores de disco.
- Cierre seguro: cancela y espera las copias activas.
- Reinicio del estado de deshacer al cambiar de carpeta de origen.
