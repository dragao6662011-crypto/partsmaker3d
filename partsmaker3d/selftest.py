"""Autoteste rápido do programa instalado:  PartsMaker3D.exe --autoteste

Abre um modelo de exemplo, separa em partes, corta, exporta e abre a janela por um instante.
``--sem-janela`` pula a janela (servidor sem placa de vídeo). Termina com código 0 se tudo funcionou (usado ao gerar o executável) e grava o resultado em
``autoteste.txt`` na pasta de logs.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback


def _samples_dir() -> str:
    from .interface.theme import ASSETS
    return os.path.normpath(os.path.join(ASSETS, "samples"))


def run(window_test: bool = True) -> int:
    from .logging_setup import log_dir
    out = os.path.join(log_dir(), "autoteste.txt")
    lines = []

    def step(name, fn):
        t = time.perf_counter()
        res = fn()
        lines.append(f"ok  {name} ({time.perf_counter() - t:.1f} s)")
        return res

    try:
        import numpy as np

        from .core.mesh_export import export_mesh
        from .core.mesh_import import load_model
        from .cutting.plane_cut import PlaneControls, cut_mesh, plane_from_controls
        from .segmentation.auto import propose
        from .segmentation.label_cut import split_by_labels

        res = step("importar exemplo", lambda: load_model(os.path.join(_samples_dir(), "funko_cabelo_base.stl")))
        mesh = res.meshes[0].mesh
        seg = step("reconhecer partes", lambda: propose(mesh))
        split = step("separar pelas cores", lambda: split_by_labels(mesh, seg))
        assert split.valid and len(split.pieces) >= 2, "separação inválida"
        plane = plane_from_controls(mesh.bounds, PlaneControls("z", float(mesh.centroid[2])))
        cut = step("corte por plano", lambda: cut_mesh(mesh, plane))
        assert cut.valid, "corte inválido"
        with tempfile.TemporaryDirectory() as tmp:
            step("exportar STL", lambda: export_mesh(cut.positive, os.path.join(tmp, "a.stl")))
            assert os.path.getsize(os.path.join(tmp, "a.stl")) > 0

        def base_with_text():
            from .bases.base_builder import BaseSpec, TextSpec, build_base
            spec = BaseSpec(width=60, depth=30, height=8, taper=8, chamfer=1,
                            texts=[TextSpec("AÇÃO", size=8, depth=1.0),
                                   TextSpec("2026", size=5, depth=0.6, face="frente", mode="gravado")])
            r = build_base(spec)
            assert r.mesh.is_watertight and r.volume > 0, "base inválida"
            assert not any("caracteres" in w for w in r.warnings), r.warnings
        step("base com texto em relevo e gravado", base_with_text)

        from .segmentation import sam
        if sam.available():
            from .segmentation.ai import AiViews

            def ai_click():
                ai = AiViews(mesh, size=512)
                sel = ai.select(int(np.argmax(mesh.triangles_center[:, 2])))
                assert 0 < len(sel) < len(mesh.faces), "IA não reconheceu a parte"
            step("IA: clique numa parte", ai_click)
        elif getattr(sys, "frozen", False):
            raise AssertionError("modelo da IA ausente no executável (assets/models)")

        def window():
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QApplication

            from .interface.main_window import MainWindow
            app = QApplication.instance() or QApplication(sys.argv)
            win = MainWindow()
            win.show()
            QTimer.singleShot(1500, win.close)
            QTimer.singleShot(2500, app.quit)
            app.exec()
            assert np.isfinite(mesh.volume)

        if window_test:
            step("abrir a janela 3D", window)
        else:  # máquina sem placa de vídeo (servidor de build): só confere que a interface carrega
            step("carregar a interface", lambda: __import__("partsmaker3d.interface.main_window"))
        lines.append("TUDO OK")
        code = 0
    except Exception:  # noqa: BLE001
        lines.append("FALHOU:\n" + traceback.format_exc())
        code = 1
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if sys.stdout is not None:
        print("\n".join(lines))
    return code
