"""Teste visual dos encaixes: corta o pescoço, mostra a sugestão, valida, aplica e
captura as vistas em corte e explodida.

Uso:  python tools/screenshot_connectors.py modelo saida_prefixo [--y-up] [--height 100] [--z 53]
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_API", "pyside6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from partsmaker3d.cutting.plane_cut import PlaneControls  # noqa: E402
from partsmaker3d.interface.main_window import MainWindow  # noqa: E402
from partsmaker3d.interface.theme import apply_palette  # noqa: E402
from partsmaker3d.project.operations import ImportOptions  # noqa: E402
from screenshot import wait  # noqa: E402


def pump(app, n=40):
    for _ in range(n):
        app.processEvents()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--y-up", action="store_true")
    ap.add_argument("--height", type=float)
    ap.add_argument("--z", type=float, default=53.0)
    args = ap.parse_args()
    app = QApplication([])
    apply_palette(app)
    win = MainWindow()
    win.resize(1440, 880)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=args.y_up, target_height_mm=args.height)
    win.show_repair_results = lambda results: None
    win.show_cut_notes = lambda notes: None
    win.open_model(os.path.abspath(args.model))
    wait(app, win)
    win.start_cut()
    win.cut_panel.set_controls(PlaneControls("z", args.z))
    win.cut_panel._emit()
    win.confirm_cut()
    wait(app, win)
    win.start_connectors()
    wait(app, win)
    import time
    t0 = time.time()
    while not win.viewport._preview_names and time.time() - t0 < 3:
        pump(app)
    win.build_connectors(win.conn_panel.config())
    wait(app, win)
    win.viewport.view("front")
    pump(app)
    win.grab().save(args.out + "_sugestao.png")
    print("checks:", win.conn_panel.checks.text()[:300])
    win.apply_connectors(win.conn_panel.config())
    pump(app)
    win.viewport.view("front")
    win.toggle_section(True)
    pump(app)
    win.grab().save(args.out + "_corte.png")
    win.toggle_section(False)
    win.close_connectors()
    win.toggle_explode(True)
    win.viewport.view("iso")
    pump(app)
    win.grab().save(args.out + "_explodida.png")
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
