"""Teste visual de bases e totens: importa um modelo, cria uma base com textos e um totem.

Uso:  python tools/screenshot_base.py modelo saida_prefixo [--y-up] [--height 100]
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_API", "pyside6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from partsmaker3d.bases.base_builder import BaseSpec, TextSpec  # noqa: E402
from partsmaker3d.interface.main_window import MainWindow  # noqa: E402
from partsmaker3d.interface.theme import apply_palette  # noqa: E402
from partsmaker3d.project.operations import ImportOptions  # noqa: E402
from screenshot import wait  # noqa: E402


def settle(app, win, n=40):
    for _ in range(n):
        app.processEvents()
    wait(app, win)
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
    win.resize(1440, 900)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=args.y_up, target_height_mm=args.height)
    win.show_repair_results = lambda results: None
    win.open_model(os.path.abspath(args.model))
    wait(app, win)

    # 1) base sob o boneco: redonda? não, retangular com chanfro e texto na frente e no topo
    win.selected = [win.doc.parts[0].id]
    win.start_base()
    p = win.base_panel
    spec = p.spec()
    spec.taper, spec.chamfer, spec.corner_radius = 8.0, 1.5, 3.0
    spec.texts = [TextSpec("FERNANDO", size=5.0, depth=0.8, face="frente"),
                  TextSpec("2026", size=4.0, depth=0.6, face="topo", mode="gravado",
                           offset_v=-spec.depth / 2 + 5)]
    p.start(spec, "Base para o boneco")
    settle(app, win)
    win.viewport.view("iso")
    settle(app, win, 10)
    win.grab().save(args.out + "_previa.png")
    print("info:", p.info.text())
    win.confirm_base()
    settle(app, win)

    # 2) totem ao lado
    win.selected = []
    win.parts_panel.select_ids([])
    win.start_base()
    t = BaseSpec.totem()
    t.texts = [TextSpec("CAMPEÃO", size=8.0, depth=1.0, face="frente", offset_v=10),
               TextSpec("de xadrez", size=6.0, depth=0.8, face="frente", mode="gravado", offset_v=-6)]
    b = win.doc.state.bounds()
    t.center = (float(b[1][0] + 45), 0.0, float(b[0][2]))
    p.start(t, "Novo totem")
    p.shape.setCurrentIndex(p.shape.findData("totem"))
    settle(app, win)
    print("info totem:", p.info.text())
    win.grab().save(args.out + "_totem_previa.png")
    win.confirm_base()
    settle(app, win)
    win.viewport.view("iso")
    settle(app, win, 10)
    win.grab().save(args.out + "_resultado.png")
    print("parts", [(q.name, q.extents.round(1).tolist(), q.mesh.is_watertight) for q in win.doc.parts])
    print("status", win.statusBar().currentMessage())
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
