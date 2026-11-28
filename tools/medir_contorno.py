"""Mede a ferramenta Contorno neste computador (para achar travamentos).

Uso:  python tools/medir_contorno.py caminho\\do\\modelo.stl
Mostra quanto tempo cada etapa leva e se a tela fica parada enquanto o mouse passa.
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_API", "pyside6")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from partsmaker3d.interface.main_window import MainWindow  # noqa: E402
from partsmaker3d.project.operations import ImportOptions  # noqa: E402
from screenshot import wait  # noqa: E402


def main():
    model = sys.argv[1]
    app = QApplication([])
    win = MainWindow()
    win.resize(1440, 880)
    win.show()
    win.ask_import_options = lambda r, reps: ImportOptions()
    t = time.perf_counter()
    win.open_model(os.path.abspath(model))
    wait(app, win)
    print(f"abrir: {time.perf_counter() - t:.1f} s")
    t = time.perf_counter()
    win.start_parts()
    wait(app, win)
    print(f"preparar a pintura: {time.perf_counter() - t:.1f} s")
    p = win._painter
    c = p.centers
    print(f"triângulos: {len(c)}")
    lo, hi = c.min(axis=0), c.max(axis=0)
    # caminho de teste: frente do modelo, de 10% a 30% da altura (pernas)
    z = (c[:, 2] - lo[2]) / max(hi[2] - lo[2], 1e-9)
    band = np.nonzero((z > 0.1) & (z < 0.3))[0]
    front = band[c[band, 1] < np.percentile(c[band, 1], 15)]
    front = front[np.argsort(c[front, 2])]
    p._arrays()
    f = int(front[len(front) // 2])
    t = time.perf_counter()
    r1 = p.plane_ring(f, c[f], win.seg_panel.radius_mm())
    print(f"corte numa direção nova: {(time.perf_counter() - t) * 1000:.0f} ms ({'ok' if r1 else 'sem anel'})")
    if r1 is not None:
        ts = []
        calls = {"n": 0}
        orig_axis = p._best_axis

        def counted(*a, **k):
            calls["n"] += 1
            return orig_axis(*a, **k)
        p._best_axis = counted
        for g in front[:: max(1, len(front) // 15)][:15]:
            t = time.perf_counter()
            p.plane_ring(int(g), c[g], win.seg_panel.radius_mm(), r1.axis)
            ts.append((time.perf_counter() - t) * 1000)
        p._best_axis = orig_axis
        print(f"   (direção recalculada {calls['n']} de {len(ts)} vezes; tempos ms: {np.round(ts).astype(int).tolist()})")
        print(f"corte deslizando (mesma direção): média {np.mean(ts):.0f} ms, máx {np.max(ts):.0f} ms")
    # passa o mouse por 6 s com a tela desenhando de verdade e mede as paradas da tela
    win.seg_panel.set_tool("contorno")
    gaps, last = [], [time.perf_counter()]

    def beat():
        now = time.perf_counter()
        gaps.append(now - last[0])
        last[0] = now
    hb = QTimer()
    hb.setInterval(10)
    hb.timeout.connect(beat)
    hb.start()
    renders = []
    orig = win.viewport.plotter.render

    def timed_render(*a, **k):
        t0 = time.perf_counter()
        out = orig(*a, **k)
        renders.append((time.perf_counter() - t0) * 1000)
        return out
    win.viewport.plotter.render = timed_render
    t0 = time.perf_counter()
    k = 0
    while time.perf_counter() - t0 < 6:
        g = int(front[min(int(k * len(front) / 200), len(front) - 1)])
        k += 1
        win._contour_hover(g, c[g])
        end = time.perf_counter() + 0.03
        while time.perf_counter() < end:
            app.processEvents()
    g = np.array(gaps[5:]) * 1000
    print(f"tela durante o mouse: parada máx {g.max():.0f} ms, 95% abaixo de {np.percentile(g, 95):.0f} ms")
    if renders:
        print(f"desenho da tela: {len(renders)} vezes, média {np.mean(renders):.0f} ms, máx {np.max(renders):.0f} ms")
    hb.stop()
    wait(app, win)
    while win._contour_busy:
        app.processEvents()
    win.doc.dirty = False
    win.close()


if __name__ == "__main__":
    main()
