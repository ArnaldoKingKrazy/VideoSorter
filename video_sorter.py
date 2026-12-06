#!/usr/bin/env python3
"""Video Sorter Carousel.

Clasificador de vídeos con vista previa: carga una carpeta de origen, reproduce
los vídeos y muévelos a carpetas destino con botones o atajos de teclado.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

try:
    from send2trash import send2trash
    HAS_SEND2TRASH = True
except ImportError:
    HAS_SEND2TRASH = False

APP_NAME = "Video Sorter"
APP_VERSION = "1.1.0"
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".flv", ".wmv"}
CONFIG_PATH = Path.home() / ".config" / "video-sorter-carousel" / "config.json"
TRANSFER_CHUNK = 1024 * 1024


def _system_trash(path: Path) -> bool:
    """Envía a la papelera del sistema. Devuelve False si no es posible."""
    if HAS_SEND2TRASH:
        try:
            send2trash(str(path))
            return True
        except Exception:  # noqa: BLE001 - se intenta el siguiente método
            pass

    # Respaldo para sistemas sin send2trash pero con GLib/GIO (habitual en Linux).
    try:
        subprocess.run(
            ["gio", "trash", "--", str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


class FileTransferWorker(QThread):
    progress = Signal(str, int)  # (nombre_archivo, porcentaje 0-100)
    finished_transfer = Signal(bool, str, object, object)  # (ok, error, destino, origen)

    def __init__(self, src_file: Path, target_file: Path, parent=None):
        super().__init__(parent)
        self.src_file = src_file
        self.target_file = target_file
        self._cancel_requested = False

    def cancel(self) -> None:
        self._cancel_requested = True

    def run(self):
        created_target = False
        self.progress.emit(self.src_file.name, 0)
        try:
            # Si origen y destino están en el mismo sistema de archivos, el
            # movimiento es atómico e instantáneo (no hace falta copiar).
            try:
                same_device = (
                    self.src_file.stat().st_dev
                    == self.target_file.parent.stat().st_dev
                )
            except OSError:
                same_device = False

            if same_device and not self._cancel_requested:
                os.replace(self.src_file, self.target_file)
                self.progress.emit(self.src_file.name, 100)
                self.finished_transfer.emit(True, "", self.target_file, self.src_file)
                return

            total = self.src_file.stat().st_size
            copied = 0
            last_pct = -1
            created_target = True

            with self.src_file.open("rb") as source, self.target_file.open("wb") as dest:
                while True:
                    if self._cancel_requested:
                        raise InterruptedError("Movimiento cancelado")
                    chunk = source.read(TRANSFER_CHUNK)
                    if not chunk:
                        break
                    dest.write(chunk)
                    copied += len(chunk)
                    pct = 100 if total == 0 else min(100, int(copied * 100 / total))
                    if pct != last_pct:
                        self.progress.emit(self.src_file.name, pct)
                        last_pct = pct

            shutil.copystat(self.src_file, self.target_file)
            self.src_file.unlink()
            self.progress.emit(self.src_file.name, 100)
            self.finished_transfer.emit(True, "", self.target_file, self.src_file)
        except Exception as exc:  # noqa: BLE001 - se informa a la interfaz
            if created_target:
                try:
                    self.target_file.unlink(missing_ok=True)
                except OSError:
                    pass
            self.finished_transfer.emit(False, str(exc), self.target_file, self.src_file)


class VideoCarouselApp(QMainWindow):
    def __init__(self, initial_folder: Path | None = None):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} Carousel")
        self.resize(1180, 740)
        self.setAcceptDrops(True)

        self.source_dir: Path | None = None
        self.videos: list[Path] = []
        self.current_index: int = -1
        self.dest_dirs: list[Path] = []
        self.dest_buttons: list[QPushButton] = []
        # Almacena (ruta_actual, ruta_original) para poder deshacer movimientos
        self.undo_stack: list[tuple[Path, Path]] = []
        self.active_workers: list[FileTransferWorker] = []
        self._closing = False

        self._build_ui()
        self._init_player()
        self._bind_shortcuts()
        self._load_config()

        if initial_folder is not None:
            self.open_source_folder(initial_folder)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_vbox = QVBoxLayout(central)
        main_vbox.setContentsMargins(10, 10, 10, 10)
        main_vbox.setSpacing(10)

        # --- Barra Superior de Progreso de Copia ---
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.lbl_copy_status = QLabel("Listo")
        self.lbl_copy_status.setMinimumWidth(260)
        top_bar.addWidget(self.lbl_copy_status)

        self.progress_copy = QProgressBar()
        self.progress_copy.setRange(0, 100)
        self.progress_copy.setValue(0)
        self.progress_copy.setFormat("%p%")
        top_bar.addWidget(self.progress_copy, stretch=1)

        main_vbox.addLayout(top_bar)

        # --- Cuerpo Principal (Video a la izquierda, Controles a la derecha) ---
        root_layout = QHBoxLayout()
        root_layout.setSpacing(12)
        main_vbox.addLayout(root_layout, stretch=1)

        # --- Panel Izquierdo: Carrusel de Video ---
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        self.lbl_current_file = QLabel("Sin video cargado")
        self.lbl_current_file.setStyleSheet("font-weight: bold;")
        left_layout.addWidget(self.lbl_current_file)

        viewer_row = QHBoxLayout()
        viewer_row.setSpacing(6)

        self.btn_prev = QPushButton("<")
        self.btn_prev.setFixedWidth(44)
        self.btn_prev.clicked.connect(self.prev_video)
        viewer_row.addWidget(self.btn_prev)

        self.video_widget = QVideoWidget()
        self.video_widget.setStyleSheet("background-color: #111111; border-radius: 6px;")
        self.video_widget.setMinimumSize(640, 420)
        viewer_row.addWidget(self.video_widget, stretch=1)

        self.btn_next = QPushButton(">")
        self.btn_next.setFixedWidth(44)
        self.btn_next.clicked.connect(self.next_video)
        viewer_row.addWidget(self.btn_next)

        left_layout.addLayout(viewer_row, stretch=1)

        controls_row = QHBoxLayout()
        self.btn_play_pause = QPushButton("Pausar / Reproducir")
        self.btn_play_pause.clicked.connect(self.toggle_pause)
        controls_row.addWidget(self.btn_play_pause)

        self.slider_pos = QSlider(Qt.Orientation.Horizontal)
        self.slider_pos.setRange(0, 1000)
        self.slider_pos.sliderMoved.connect(self._seek_slider)
        controls_row.addWidget(self.slider_pos, stretch=1)

        left_layout.addLayout(controls_row)

        volume_row = QHBoxLayout()
        volume_row.setSpacing(6)
        volume_row.addWidget(QLabel("Volumen"))
        self.slider_volume = QSlider(Qt.Orientation.Horizontal)
        self.slider_volume.setRange(0, 100)
        self.slider_volume.setValue(80)
        self.slider_volume.setMaximumWidth(140)
        self.slider_volume.valueChanged.connect(self._set_volume)
        self.slider_volume.sliderReleased.connect(self._save_config)
        volume_row.addWidget(self.slider_volume)
        self.lbl_volume = QLabel("80%")
        volume_row.addWidget(self.lbl_volume)
        volume_row.addStretch(1)
        left_layout.addLayout(volume_row)

        root_layout.addWidget(left_panel, stretch=1)

        # --- Panel Derecho: Carpetas, Botones Destino, Papelera y Reset ---
        right_panel = QWidget()
        right_panel.setFixedWidth(300)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        self.btn_pick_source = QPushButton("Seleccionar carpeta principal")
        self.btn_pick_source.clicked.connect(self.select_source_folder)
        right_layout.addWidget(self.btn_pick_source)

        self.lbl_source = QLabel("Origen: Ninguna")
        self.lbl_source.setWordWrap(True)
        right_layout.addWidget(self.lbl_source)

        self.lbl_counter = QLabel("Videos: 0 / 0")
        right_layout.addWidget(self.lbl_counter)

        self.video_list = QListWidget()
        self.video_list.currentRowChanged.connect(self._on_list_row_selected)
        right_layout.addWidget(self.video_list, stretch=1)

        self.btn_add_dest = QPushButton("+ Agregar carpeta destino")
        self.btn_add_dest.clicked.connect(self.add_dest_folder)
        right_layout.addWidget(self.btn_add_dest)

        self.dest_buttons_container = QVBoxLayout()
        self.dest_buttons_container.setSpacing(6)
        right_layout.addLayout(self.dest_buttons_container)

        self.btn_trash = QPushButton("Enviar a papelera (Supr)")
        self.btn_trash.clicked.connect(self.send_current_to_trash)
        right_layout.addWidget(self.btn_trash)

        self.btn_undo = QPushButton("Deshacer último movimiento (Ctrl+Z)")
        self.btn_undo.clicked.connect(self.undo_last_move)
        self.btn_undo.setEnabled(False)
        right_layout.addWidget(self.btn_undo)

        self.btn_reset_folders = QPushButton("Resetear carpetas")
        self.btn_reset_folders.clicked.connect(self.reset_folders)
        right_layout.addWidget(self.btn_reset_folders)

        root_layout.addWidget(right_panel)

    def _init_player(self):
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.8)

        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_widget)

        self.player.positionChanged.connect(self._on_position_changed)
        self.player.errorOccurred.connect(self._on_player_error)

    def _set_volume(self, value: int):
        if hasattr(self, "audio_output"):
            self.audio_output.setVolume(value / 100.0)
        self.lbl_volume.setText(f"{value}%")

    def _on_player_error(self, _error, error_string: str):
        if error_string and not self._closing:
            QMessageBox.warning(self, "Error de reproducción", error_string)

    def _on_position_changed(self, position_ms: int):
        duration_ms = self.player.duration()
        if duration_ms > 0 and not self.slider_pos.isSliderDown():
            ratio = max(0.0, min(1.0, position_ms / duration_ms))
            self.slider_pos.setValue(int(ratio * 1000))

    def _bind_shortcuts(self):
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, activated=self.prev_video)
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, activated=self.next_video)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, activated=self.toggle_pause)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self, activated=self.send_current_to_trash)
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self.undo_last_move)

        for idx in range(9):
            key = getattr(Qt.Key, f"Key_{idx + 1}")
            QShortcut(QKeySequence(key), self, activated=lambda i=idx: self._trigger_dest_index(i))

    def _trigger_dest_index(self, idx: int):
        if 0 <= idx < len(self.dest_dirs):
            self.move_current_video_to(self.dest_dirs[idx])

    def _load_config(self):
        if not CONFIG_PATH.exists():
            return
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for folder in data.get("dest_dirs", []):
                p = Path(folder).expanduser()
                if p.is_dir() and p not in self.dest_dirs:
                    self.dest_dirs.append(p.resolve())
            self._rebuild_dest_buttons()

            volume = data.get("volume")
            if isinstance(volume, (int, float)):
                volume = max(0.0, min(1.0, float(volume)))
                self.audio_output.setVolume(volume)
                self.slider_volume.setValue(round(volume * 100))

            src = data.get("source_dir")
            if src:
                path = Path(src).expanduser()
                if path.is_dir():
                    self._load_source_folder(path.resolve())
        except (OSError, ValueError, TypeError):
            # Una configuración corrupta no debe impedir abrir la aplicación.
            pass

    def _save_config(self):
        payload = {
            "source_dir": str(self.source_dir) if self.source_dir else None,
            "dest_dirs": [str(p) for p in self.dest_dirs],
            "volume": round(self.audio_output.volume(), 2),
        }
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            print(f"No se pudo guardar la configuración: {exc}", file=sys.stderr)

    def select_source_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Seleccionar carpeta con videos")
        if folder:
            self.open_source_folder(Path(folder), save=True)

    def open_source_folder(self, folder: Path, save: bool = True):
        folder = folder.expanduser().resolve()
        if not folder.is_dir():
            QMessageBox.warning(self, "Carpeta inválida", f"No existe la carpeta:\n{folder}")
            return
        self._load_source_folder(folder)
        if save:
            self._save_config()

    def _load_source_folder(self, folder: Path):
        if self.source_dir is not None and folder != self.source_dir:
            self.undo_stack.clear()
            self.btn_undo.setEnabled(False)

        self.source_dir = folder
        self.lbl_source.setText(f"Origen: {folder}")
        try:
            self.videos = sorted(
                (
                    f
                    for f in folder.iterdir()
                    if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS
                ),
                key=lambda p: p.name.lower(),
            )
        except OSError as exc:
            self.videos = []
            QMessageBox.critical(
                self, "Error al leer la carpeta", f"No se pudo leer {folder}:\n{exc}"
            )

        self.video_list.blockSignals(True)
        self.video_list.clear()
        for video in self.videos:
            self.video_list.addItem(video.name)
        self.video_list.blockSignals(False)

        self.current_index = 0 if self.videos else -1
        # Al cargar una carpeta no se reproduce automáticamente el primer vídeo.
        self._refresh_view(autoplay=False)

    def add_dest_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Seleccionar carpeta destino")
        if not folder:
            return
        target = Path(folder).expanduser().resolve()
        if self.source_dir is not None and target == self.source_dir:
            QMessageBox.warning(
                self, "Carpeta inválida", "La carpeta destino no puede ser igual al origen."
            )
            return
        if target not in self.dest_dirs:
            self.dest_dirs.append(target)
            self._rebuild_dest_buttons()
            self._save_config()

    def reset_folders(self):
        reply = QMessageBox.question(
            self,
            "Resetear carpetas",
            "¿Deseas borrar todas las carpetas destino y quitar la carpeta principal actual?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.player.stop()
        self.player.setSource(QUrl())

        self.dest_dirs.clear()
        self._rebuild_dest_buttons()
        self.undo_stack.clear()
        self.btn_undo.setEnabled(False)

        self.source_dir = None
        self.videos.clear()
        self.current_index = -1
        self.video_list.clear()
        self.lbl_source.setText("Origen: Ninguna")
        self.lbl_counter.setText("Videos: 0 / 0")
        self.lbl_current_file.setText("Sin video cargado")
        self.slider_pos.setValue(0)
        self.progress_copy.setValue(0)
        self.lbl_copy_status.setText("Listo")

        if CONFIG_PATH.exists():
            try:
                CONFIG_PATH.unlink()
            except OSError:
                pass

    def _rebuild_dest_buttons(self):
        while self.dest_buttons_container.count():
            item = self.dest_buttons_container.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.dest_buttons.clear()

        for idx, folder in enumerate(self.dest_dirs):
            shortcut_hint = f"[{idx + 1}] " if idx < 9 else ""
            btn = QPushButton(f"{shortcut_hint}{folder.name}")
            btn.setToolTip(str(folder))
            btn.clicked.connect(
                lambda _checked=False, dest=folder: self.move_current_video_to(dest)
            )
            self.dest_buttons_container.addWidget(btn)
            self.dest_buttons.append(btn)

    def _refresh_view(self, autoplay: bool = True):
        total = len(self.videos)
        if total == 0 or self.current_index < 0:
            self.lbl_counter.setText("Videos: 0 / 0")
            self.lbl_current_file.setText("No hay videos en la carpeta origen")
            self.player.stop()
            self.slider_pos.setValue(0)
            return

        self.current_index = max(0, min(self.current_index, total - 1))
        current_file = self.videos[self.current_index]

        self.lbl_counter.setText(f"Videos: {self.current_index + 1} / {total}")
        self.lbl_current_file.setText(current_file.name)

        self.video_list.blockSignals(True)
        self.video_list.setCurrentRow(self.current_index)
        self.video_list.blockSignals(False)

        self.player.setSource(QUrl.fromLocalFile(str(current_file)))
        if autoplay:
            self.player.play()

    def _on_list_row_selected(self, row: int):
        if 0 <= row < len(self.videos):
            self.current_index = row
            self._refresh_view()

    def prev_video(self):
        if self.videos:
            self.current_index = (self.current_index - 1) % len(self.videos)
            self._refresh_view()

    def next_video(self):
        if self.videos:
            self.current_index = (self.current_index + 1) % len(self.videos)
            self._refresh_view()

    def toggle_pause(self):
        if not self.videos:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _seek_slider(self, value: int):
        duration_ms = self.player.duration()
        if duration_ms > 0:
            self.player.setPosition(int((value / 1000.0) * duration_ms))

    def _unique_destination(self, dest_folder: Path, filename: str) -> Path:
        candidate = dest_folder / filename
        if not candidate.exists():
            return candidate
        stem = Path(filename).stem
        suffix = Path(filename).suffix
        counter = 1
        while True:
            candidate = dest_folder / f"{stem} ({counter}){suffix}"
            if not candidate.exists():
                return candidate
            counter += 1

    def _advance_immediately_from_index(self, idx: int):
        if 0 <= idx < len(self.videos):
            self.videos.pop(idx)
            self.video_list.takeItem(idx)
            if not self.videos:
                self.current_index = -1
            elif idx < self.current_index:
                self.current_index = max(0, self.current_index - 1)
            else:
                self.current_index = max(0, min(self.current_index, len(self.videos) - 1))
            self._refresh_view()

    def _start_transfer_worker(self, src_file: Path, target_file: Path):
        self.player.stop()
        self.player.setSource(QUrl())

        removed_idx = self.current_index
        self._advance_immediately_from_index(removed_idx)

        self.progress_copy.setValue(0)
        self.lbl_copy_status.setText(f"Moviendo {src_file.name}: 0%")

        worker = FileTransferWorker(src_file, target_file, self)
        self.active_workers.append(worker)

        worker.progress.connect(self._on_transfer_progress)
        worker.finished_transfer.connect(
            lambda ok, err, dst, src, w=worker: self._on_transfer_finished(w, ok, err, dst, src)
        )
        worker.start()

    def _on_transfer_progress(self, filename: str, pct: int):
        self.progress_copy.setValue(pct)
        self.lbl_copy_status.setText(f"Moviendo {filename}: {pct}%")

    def _on_transfer_finished(
        self,
        worker: FileTransferWorker,
        ok: bool,
        err: str,
        target_file: Path,
        src_file: Path,
    ):
        if worker in self.active_workers:
            self.active_workers.remove(worker)
        worker.deleteLater()

        if self._closing:
            return

        if ok:
            self.progress_copy.setValue(100)
            self.lbl_copy_status.setText(f"Completado: {src_file.name} (100%)")
            self.undo_stack.append((target_file, src_file))
            self.btn_undo.setEnabled(True)
        else:
            self.progress_copy.setValue(0)
            self.lbl_copy_status.setText("Error al mover")
            QMessageBox.critical(
                self, "Error al mover", f"No se pudo mover {src_file.name}:\n{err}"
            )
            if src_file.exists() and self.source_dir and src_file.parent == self.source_dir:
                self._load_source_folder(self.source_dir)

    def move_current_video_to(self, dest_folder: Path):
        if not self.videos or self.current_index < 0:
            return
        if not dest_folder.exists() or not dest_folder.is_dir():
            QMessageBox.warning(self, "Destino no existe", f"No existe: {dest_folder}")
            return
        if self.source_dir is not None and dest_folder.resolve() == self.source_dir:
            QMessageBox.warning(
                self, "Destino inválido", "La carpeta destino no puede ser igual al origen."
            )
            return

        src_file = self.videos[self.current_index]
        target_file = self._unique_destination(dest_folder, src_file.name)
        self._start_transfer_worker(src_file, target_file)

    def send_current_to_trash(self):
        if not self.videos or self.current_index < 0:
            return

        src_file = self.videos[self.current_index]
        self.player.stop()
        self.player.setSource(QUrl())

        if _system_trash(src_file):
            self.lbl_copy_status.setText(f"A papelera: {src_file.name}")
            self.progress_copy.setValue(100)
            self._advance_immediately_from_index(self.current_index)
            return

        # Último recurso: mover a una carpeta "Papelera" junto al vídeo.
        try:
            trash_folder = src_file.parent / "Papelera"
            trash_folder.mkdir(exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Error en papelera",
                f"No se pudo enviar {src_file.name} a papelera:\n{exc}",
            )
            self._refresh_view()
            return

        target_file = self._unique_destination(trash_folder, src_file.name)
        self._start_transfer_worker(src_file, target_file)

    def undo_last_move(self):
        if not self.undo_stack:
            return
        moved_file, original_path = self.undo_stack.pop()
        self.btn_undo.setEnabled(bool(self.undo_stack))

        if not moved_file.exists():
            QMessageBox.warning(
                self, "Deshacer", "El archivo movido ya no existe en el destino."
            )
            return

        self.player.stop()
        self.player.setSource(QUrl())
        restore_target = self._unique_destination(original_path.parent, original_path.name)
        try:
            shutil.move(str(moved_file), str(restore_target))
        except OSError as exc:
            QMessageBox.critical(
                self, "Deshacer", f"No se pudo restaurar {moved_file.name}:\n{exc}"
            )
            self._refresh_view()
            return

        if self.source_dir and restore_target.parent == self.source_dir:
            self._load_source_folder(self.source_dir)
            if restore_target in self.videos:
                self.current_index = self.videos.index(restore_target)
                self._refresh_view()

    def dragEnterEvent(self, event):
        if any(
            url.isLocalFile() and Path(url.toLocalFile()).is_dir()
            for url in event.mimeData().urls()
        ):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.is_dir():
                    self.open_source_folder(path)
                    event.acceptProposedAction()
                    return
        event.ignore()

    def closeEvent(self, event):
        self._closing = True
        self.player.stop()
        for worker in list(self.active_workers):
            worker.cancel()
        for worker in list(self.active_workers):
            if not worker.wait(5000):
                worker.wait()
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="video-sorter",
        description="Clasifica vídeos con vista previa y carpetas destino.",
    )
    parser.add_argument("folder", nargs="?", help="Carpeta inicial con los vídeos")
    parser.add_argument(
        "--version", action="version", version=f"{APP_NAME} {APP_VERSION}"
    )
    args = parser.parse_args(argv)

    QApplication.setApplicationName(APP_NAME)
    QApplication.setApplicationVersion(APP_VERSION)
    QApplication.setOrganizationName("Arnaldo Ruiz")

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    window = VideoCarouselApp(
        initial_folder=Path(args.folder) if args.folder else None
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
