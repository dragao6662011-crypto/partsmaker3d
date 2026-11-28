"""Teste de fumaça da interface (requer display; no Linux use xvfb-run)."""
import os
import time

import numpy as np
import pytest

pytest.importorskip("pytestqt")
if not os.environ.get("DISPLAY") and os.name != "nt":
    pytest.skip("sem display", allow_module_level=True)

from PySide6.QtCore import QThreadPool  # noqa: E402

from partsmaker3d.interface.main_window import MainWindow  # noqa: E402
from partsmaker3d.project.operations import ImportOptions  # noqa: E402


def wait_idle(qtbot, win, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        qtbot.wait(30)
        if not win._busy and not win._pending_reports and QThreadPool.globalInstance().activeThreadCount() == 0:
            qtbot.wait(30)
            return
    raise TimeoutError


@pytest.fixture
def win(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    w.show_repair_results = lambda results: setattr(w, "_last_repairs", results)
    w.confirm_discard = lambda: True  # sem diálogos modais no teste
    yield w
    w.doc.dirty = False
    w.viewport.close()


def test_full_flow(win, qtbot, models, tmp_path):
    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=True, target_height_mm=100)
    win.open_model(str(models / "boneco_teste.glb"))
    wait_idle(qtbot, win)
    assert len(win.doc.parts) == 1
    assert np.isclose(win.doc.parts[0].extents[2], 100)
    assert "pronta" in win.lbl_state.text()
    assert win.a_export.isEnabled() and win.a_undo.isEnabled()
    assert not win.a_cut_plane.isEnabled()  # etapa futura: visível porém desativada

    # importar um segundo modelo (com defeitos) no mesmo projeto: correção automática
    win.ask_import_options = lambda r, reps: ImportOptions()
    win.open_model(str(models / "boneco_com_defeitos.stl"), new_project=False)
    wait_idle(qtbot, win)
    assert len(win.doc.parts) == 2
    assert all(r.after.printable for r in win._last_repairs)

    # seleção pelo painel e operações
    pid = win.doc.parts[1].id
    win.parts_panel.select_ids([pid])
    win._on_list_selection([pid])
    win._rotate("z", 90)
    win.undo()
    win.redo()
    win.undo()
    assert win.doc.parts[1].extents[0] < win.doc.parts[1].extents[1] + 20

    # unidade de exibição
    win.unit_combo.setCurrentIndex(1)  # cm
    assert "cm" in win.lbl_dims.text()

    # vistas
    for v in ("front", "side", "top", "iso"):
        win.viewport.view(v)

    # salvar e reabrir
    assert win._save_to(str(tmp_path / "proj.pm3d"))
    win.open_project_file(str(tmp_path / "proj.pm3d"))
    assert len(win.doc.parts) == 2

    # exportar
    info = win.export_with(str(tmp_path / "saida"), "Teste", "stl", "separate", show_result=False)
    assert len(info["pieces"]) == 2 and all(os.path.isfile(f) for f in info["pieces"])


def test_click_selects_part(win, qtbot, models):
    win.ask_import_options = lambda r, reps: ImportOptions()
    win.open_model(str(models / "boneco_com_defeitos.stl"))
    wait_idle(qtbot, win)
    win.viewport.view("front")
    w, h = win.viewport.plotter.window_size
    pid = win.viewport.pick_at(w // 2, h // 2)
    assert pid == win.doc.parts[0].id
    win._on_viewport_click(pid)
    assert win.selected == [pid]
    assert win.viewport.pick_at(2, 2) is None
