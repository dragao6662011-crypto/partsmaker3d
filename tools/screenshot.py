"""Abre a interface, importa um modelo e salva capturas de tela (teste visual).

Uso:  python tools/screenshot.py modelo.glb saida_prefixo [--y-up] [--height 100]
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_API", "pyside6")

from PySide6.QtCore import QThreadPool  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from partsmaker3d.interface.main_window import MainWindow  # noqa: E402
from partsmaker3d.interface.theme import apply_palette  # noqa: E402
from partsmaker3d.project.operations import ImportOptions  # noqa: E402


def wait(app, win, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if not win._busy and QThreadPool.globalInstance().activeThreadCount() == 0 and not win._pending_reports:
            app.processEvents()
            return
        time.sleep(0.02)
    raise TimeoutError


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--y-up", action="store_true")
    ap.add_argument("--height", type=float)
    ap.add_argument("--no-repair", action="store_true")
    args = ap.parse_args()
    app = QApplication([])
    apply_palette(app)
    win = MainWindow()
    win.resize(1440, 880)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions(
        y_up_to_z_up=args.y_up, target_height_mm=args.height, repair=not args.no_repair)
    win.show_repair_results = lambda results: None
    win.open_model(os.path.abspath(args.model))
    wait(app, win)
    for _ in range(10):
        app.processEvents()
    win.viewport.plotter.render()
    win.grab().save(args.out + "_janela.png")
    win.viewport.screenshot(args.out + "_viewport.png")
    win.viewport.view("front")
    win.viewport.screenshot(args.out + "_frente.png")
    print("parts", [(p.name, p.extents.round(2).tolist()) for p in win.doc.parts])
    print("status", win.lbl_state.text(), "|", win.lbl_dims.text())
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
