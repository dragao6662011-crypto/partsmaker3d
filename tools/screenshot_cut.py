"""Teste visual do corte: importa, entra no modo de corte, captura a prévia e corta.

Uso:  python tools/screenshot_cut.py modelo saida_prefixo [--y-up] [--height 100] [--z 55]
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--y-up", action="store_true")
    ap.add_argument("--height", type=float)
    ap.add_argument("--z", type=float, default=55.0)
    ap.add_argument("--tilt", type=float, default=0.0)
    args = ap.parse_args()
    app = QApplication([])
    apply_palette(app)
    win = MainWindow()
    win.resize(1440, 880)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=args.y_up, target_height_mm=args.height)
    win.show_repair_results = lambda results: None
    win.show_cut_notes = lambda notes: print("notas:", notes)
    win.open_model(os.path.abspath(args.model))
    wait(app, win)
    win.start_cut()
    c = PlaneControls("z", args.z, args.tilt, 0.0, False)
    win.cut_panel.set_controls(c)
    win.cut_panel._emit()
    for _ in range(30):
        app.processEvents()
    win._update_cut_preview()
    win.viewport.view("front")
    app.processEvents()
    win.grab().save(args.out + "_previa.png")
    print("info:", win.cut_panel.info.text())
    win.confirm_cut()
    wait(app, win)
    win.viewport.view("iso")
    app.processEvents()
    win.grab().save(args.out + "_cortado.png")
    print("parts", [(p.name, p.extents.round(2).tolist(), p.mesh.is_watertight) for p in win.doc.parts])
    print("status", win.statusBar().currentMessage())
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
