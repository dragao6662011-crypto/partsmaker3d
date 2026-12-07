"""Teste visual de "Separar em partes": pintura sugerida e resultado explodido.

Uso:  python tools/screenshot_parts.py modelo saida_prefixo [--y-up] [--height 100]
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_API", "pyside6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from partsmaker3d.interface.main_window import MainWindow  # noqa: E402
from partsmaker3d.interface.theme import apply_palette  # noqa: E402
from partsmaker3d.project.operations import ImportOptions  # noqa: E402
from screenshot import wait  # noqa: E402


def pump(app, n=30):
    for _ in range(n):
        app.processEvents()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--y-up", action="store_true")
    ap.add_argument("--height", type=float)
    args = ap.parse_args()
    app = QApplication([])
    apply_palette(app)
    win = MainWindow()
    win.resize(1440, 880)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=args.y_up, target_height_mm=args.height)
    win.show_repair_results = lambda results: None
    win.ask_split_notes = lambda notes: print("avisos:", notes) or True
    win.open_model(os.path.abspath(args.model))
    wait(app, win)
    win.start_parts()
    wait(app, win)
    pump(app)
    win.grab().save(args.out + "_pintura.png")
    print("partes:", [p.name for p in win._painter.seg.parts], win._painter.seg.notes)
    win.seg_panel.then_connectors.setChecked(False)
    win.confirm_parts()
    wait(app, win)
    win.toggle_explode(True)
    win.viewport.view("iso")
    pump(app)
    win.grab().save(args.out + "_separado.png")
    print("peças:", [(p.name, p.mesh.is_watertight) for p in win.doc.parts])
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
