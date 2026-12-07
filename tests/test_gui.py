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
    assert not win.a_connectors.isEnabled()  # etapa futura: visível porém desativada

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


def test_cut_mode_flow(win, qtbot, models):
    from partsmaker3d.cutting.plane_cut import CutPlane, PlaneControls

    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=True, target_height_mm=100)
    win.show_cut_notes = lambda notes: None
    win.open_model(str(models / "boneco_teste.glb"))
    wait_idle(qtbot, win)
    assert win.a_cut_plane.isEnabled()
    win.start_cut()
    assert win.cut_dock.isVisible() and win.viewport.in_cut_mode
    assert not win.a_undo.isEnabled() and not win.a_export.isEnabled()  # bloqueado durante o corte

    # plano fora da peça: botão Cortar desativado
    win.cut_panel.set_controls(PlaneControls("z", 101.5))
    win.cut_panel._emit()
    win._update_cut_preview()
    assert not win.cut_panel.ok_btn.isEnabled()

    # arrastar o plano no 3D atualiza o painel
    win._on_widget_plane(np.array([0, 0, 1.0]), np.array([0, 0, 53.0]))
    assert abs(win.cut_panel.position.value() - 53.0) < 1e-6
    win._update_cut_preview()
    assert win.cut_panel.ok_btn.isEnabled()
    assert "Seção do corte" in win.cut_panel.info.text()

    # cancelar não altera nada
    win.cancel_cut()
    assert not win.viewport.in_cut_mode and len(win.doc.parts) == 1

    # cortar de verdade
    win.start_cut()
    win.cut_panel.set_controls(PlaneControls("z", 53.0))
    win.cut_panel._emit()
    win.confirm_cut()
    wait_idle(qtbot, win)
    assert [p.name for p in win.doc.parts] == ["boneco - superior", "boneco - inferior"]
    assert all(p.mesh.is_watertight for p in win.doc.parts)
    assert not win.viewport.in_cut_mode and win.tools_dock.isVisible()
    win.undo()
    assert len(win.doc.parts) == 1


def test_cut_open_mesh_offers_repair(win, qtbot, tmp_path):
    import trimesh
    s = trimesh.creation.icosphere(3, radius=10)
    trimesh.Trimesh(s.vertices, s.faces[2:], process=False).export(tmp_path / "aberta.stl")
    win.ask_import_options = lambda r, reps: ImportOptions(repair=False)
    win.open_model(str(tmp_path / "aberta.stl"))
    wait_idle(qtbot, win)
    asked = []
    win.ask_repair_before_cut = lambda msg: asked.append(msg) or True
    win.start_cut()
    win.confirm_cut()
    wait_idle(qtbot, win)
    wait_idle(qtbot, win)
    assert asked and len(win.doc.parts) == 2
    assert all(p.mesh.is_watertight for p in win.doc.parts)


def test_base_flow(win, qtbot):
    from partsmaker3d.bases import fonts
    if fonts.default_font() is None:
        pytest.skip("nenhuma fonte instalada")
    assert win.a_base.isEnabled()  # funciona mesmo sem modelo aberto
    win.start_base()
    assert win._base_mode and win.base_dock.isVisible()
    assert not win.a_export.isEnabled() and not win.a_base.isEnabled()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: win.base_panel.ok_btn.isEnabled(), timeout=20000)
    assert "Tamanho" in win.base_panel.info.text()
    win.base_panel.add_text()
    win.base_panel.t_text.setPlainText("OLÁ")
    win.base_panel.t_mode.setCurrentIndex(win.base_panel.t_mode.findData("gravado"))
    qtbot.wait(300)
    wait_idle(qtbot, win)
    win.confirm_base()
    wait_idle(qtbot, win)
    assert not win._base_mode and len(win.doc.parts) == 1
    part = win.doc.parts[0]
    assert part.mesh.is_watertight
    spec = __import__("partsmaker3d.project.operations", fromlist=["x"]).base_spec_of(part)
    assert [t.mode for t in spec.texts] == ["relevo", "gravado"]

    # editar a base selecionada
    win.selected = [part.id]
    win.start_base()
    assert win.base_panel.ok_btn.text() == "Atualizar"
    wait_idle(qtbot, win)
    win.base_panel.shape.setCurrentIndex(win.base_panel.shape.findData("redonda"))
    qtbot.wait(300)
    wait_idle(qtbot, win)
    win.confirm_base()
    wait_idle(qtbot, win)
    assert len(win.doc.parts) == 1 and win.doc.parts[0].id == part.id
    assert win.doc.parts[0].params["spec"]["shape"] == "redonda"
    win.undo()
    assert win.doc.parts[0].params["spec"]["shape"] == "retangular"

    # cancelar não muda nada
    win.start_base()
    win.cancel_base()
    assert not win._base_mode and len(win.doc.history.labels()) >= 2
