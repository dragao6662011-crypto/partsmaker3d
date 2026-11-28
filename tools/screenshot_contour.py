"""Teste visual da ferramenta Contorno (linha ao passar o mouse e região pintada).

Uso:  python tools/screenshot_contour.py modelo saida_prefixo
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_API", "pyside6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from partsmaker3d.interface.main_window import MainWindow  # noqa: E402
from partsmaker3d.interface.theme import apply_palette  # noqa: E402
from partsmaker3d.project.operations import ImportOptions  # noqa: E402
from screenshot import wait  # noqa: E402


def pump(app, secs=0.5):
    t = time.time()
    while time.time() - t < secs:
        app.processEvents()


def main():
    model, out = sys.argv[1], sys.argv[2]
    app = QApplication([])
    apply_palette(app)
    win = MainWindow()
    win.resize(1440, 880)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions()
    win.open_model(os.path.abspath(model))
    wait(app, win)
    win.start_parts()
    wait(app, win)
    win.viewport.view("front")
    pump(app)
    p = win._painter
    m = p.mesh
    lo, hi = m.bounds
    c = m.triangles_center
    # perna esquerda (lado +X): um limite no meio da perna e outro perto da base
    names = [q.name for q in p.seg.parts]
    leg = p.seg.labels == names.index("Perna esquerda")
    zl = c[leg, 2]
    zc = zl.min() + 0.8 * (zl.max() - zl.min())
    cand = np.nonzero(leg & (np.abs(c[:, 2] - zc) < 0.4))[0]
    f = cand[np.argmin(c[cand, 1])]
    idx = win.seg_panel.parts.count()
    win._seg_add_part()
    win.seg_panel.set_tool("contorno")
    win.seg_panel.contour_tip.setChecked(False)
    win._contour_hover(int(f), c[f])
    while win._contour_last is None:
        pump(app, 0.1)
    pump(app)
    win.grab().save(out + "_hover.png")
    win._paint_press(int(f), c[f])
    while win._contour_working:
        pump(app, 0.1)
    pump(app)
    z2 = zl.min() + 0.15 * (zl.max() - zl.min())
    sole = np.nonzero(leg & (np.abs(c[:, 2] - z2) < 0.4))[0]
    g = sole[np.argmin(c[sole, 1])]
    win._paint_press(int(g), c[g])
    while win._contour_working:
        pump(app, 0.1)
    pump(app)
    win.grab().save(out + "_pintado.png")
    print("faces na cor nova:", int((p.seg.labels == idx).sum()))
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
