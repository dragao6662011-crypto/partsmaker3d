"""Teste visual do encaixe do boneco na base: rebaixo com o formato dos pés e pinos.

Uso:  python tools/screenshot_base_fit.py modelo saida_prefixo [--y-up] [--height 100]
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
from screenshot_base import settle  # noqa: E402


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
    win.resize(1440, 900)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=args.y_up, target_height_mm=args.height)
    win.show_repair_results = lambda results: None
    win.open_model(os.path.abspath(args.model))
    wait(app, win)
    win.selected = [win.doc.parts[0].id]
    win.start_base()
    p = win.base_panel
    p.shape.setCurrentIndex(p.shape.findData("redonda"))
    p.width.setValue(60)
    p.pocket.setChecked(True)
    p.pins.setChecked(True)
    p.off_y.setValue(3)
    p.rot.setValue(0)
    settle(app, win)
    win.viewport.view("iso")
    settle(app, win, 10)
    win.grab().save(args.out + "_previa.png")
    print("info:", p.info.text())
    win.confirm_base()
    settle(app, win)
    fig = win.doc.parts[0]
    win.toggle_section(True) if hasattr(win, "toggle_section") else None
    win.viewport.view("front")
    settle(app, win, 10)
    win.grab().save(args.out + "_corte.png")
    print("parts", [(q.name, q.extents.round(1).tolist(), q.mesh.is_watertight) for q in win.doc.parts])
    print("figura com furos:", fig.fit_source is not None)
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
