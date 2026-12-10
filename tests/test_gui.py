"""Teste de fumaça da interface (requer display; no Linux use xvfb-run)."""
import os
import time

import numpy as np
import trimesh
import pytest

pytest.importorskip("pytestqt")
if not os.environ.get("DISPLAY") and os.name != "nt":
    pytest.skip("sem display", allow_module_level=True)

from PySide6.QtCore import QThreadPool, Qt  # noqa: E402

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
    assert win.a_connectors.isEnabled()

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
    from partsmaker3d.cutting.plane_cut import PlaneControls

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


def test_connector_flow(win, qtbot, models, tmp_path):
    from partsmaker3d.cutting.plane_cut import PlaneControls

    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=True, target_height_mm=100)
    win.show_cut_notes = lambda notes: None
    win.open_model(str(models / "boneco_teste.glb"))
    wait_idle(qtbot, win)
    win.start_cut()
    win.cut_panel.set_controls(PlaneControls("z", 53.0))
    win.cut_panel._emit()
    win.confirm_cut()
    wait_idle(qtbot, win)
    vol_before = sorted(p.mesh.volume for p in win.doc.parts)

    win.start_connectors()
    wait_idle(qtbot, win)
    assert win.conn_dock.isVisible() and not win.a_export.isEnabled()
    assert win.conn_panel.suggestions.count() >= 2
    assert win.conn_panel.suggestions.item(0).text().startswith("★")
    qtbot.waitUntil(lambda: bool(win.viewport._preview_names), timeout=3000)  # prévia desenhada
    assert win.conn_panel.apply_btn.isEnabled() is False  # precisa validar antes

    # vistas de montagem (só visual)
    win.toggle_section(True)
    win.toggle_explode(True)
    win.toggle_explode(False)
    win.toggle_section(False)

    jid0 = win.doc.state.valid_joints()[0]["id"]
    assert win.conn_panel.checked_joints() == [jid0]  # marcada por padrão
    win.build_connectors()
    wait_idle(qtbot, win)
    assert win.conn_panel.apply_btn.isEnabled(), win.conn_panel.checks.text()
    win.apply_connectors()
    assert win.doc.state.valid_joints()[0]["encaixe"] is not None
    vol_after = sorted(p.mesh.volume for p in win.doc.parts)
    assert vol_after != vol_before
    assert all(p.mesh.is_watertight for p in win.doc.parts)

    # trocar o tipo sem refazer o corte
    win.conn_panel.suggestions.setCurrentRow(1)
    qtbot.waitUntil(lambda: win.conn_panel.checked_joints() == [jid0], timeout=3000)  # trocar o tipo marca
    win.build_connectors()
    wait_idle(qtbot, win)
    win.apply_connectors()
    assert len(win.doc.parts) == 2

    win.remove_connectors(win.doc.state.valid_joints()[0]["id"])
    wait_idle(qtbot, win)
    assert win.doc.state.valid_joints()[0]["encaixe"] is None
    assert np.allclose(sorted(p.mesh.volume for p in win.doc.parts), vol_before)
    win.close_connectors()
    assert not win.conn_dock.isVisible() and win.a_export.isEnabled()
    win.undo()  # desfaz a remoção: volta o encaixe
    assert win.doc.state.valid_joints()[0]["encaixe"] is not None


def test_connectors_need_a_cut(win, qtbot, models, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a))
    win.ask_import_options = lambda r, reps: ImportOptions()
    win.open_model(str(models / "boneco_teste.glb"))
    wait_idle(qtbot, win)
    win.start_connectors()
    assert shown and not win.conn_dock.isVisible()


def test_profiles_dialog_and_calibration(win, tmp_path):
    from partsmaker3d.connectors.tolerance import load_profiles
    from partsmaker3d.interface.dialogs import ProfilesDialog
    import trimesh
    dlg = ProfilesDialog(win)
    dlg.add_profile()
    dlg.table.item(dlg.table.rowCount() - 1, 1).setText("0,22")
    dlg.save()
    mine = [p for p in load_profiles() if p.name.startswith("Meu perfil")]
    assert mine and abs(mine[0].slide_clearance - 0.22) < 1e-9
    paths = ProfilesDialog(win).export_calibration(str(tmp_path))
    assert len(paths) == 2 and all(trimesh.load(p).is_watertight for p in paths)


def test_parts_mode_flow(win, qtbot, models):
    win.ask_import_options = lambda r, reps: ImportOptions()
    win.open_model(str(models / "funko_cabelo_base.stl"))
    wait_idle(qtbot, win)
    assert win.a_parts.isEnabled()
    win.start_parts()
    wait_idle(qtbot, win)
    assert win.seg_dock.isVisible() and win.viewport.in_paint_mode and not win.a_export.isEnabled()
    seg = win._painter.seg
    names = [p.name for p in seg.parts]
    ai_on = __import__("partsmaker3d.segmentation.sam", fromlist=["x"]).available()
    # com a IA: peças como o Fernando monta (braços no corpo, pernas juntas)
    expected = ("Cabeça", "Corpo", "Pernas", "Base") if ai_on else \
        ("Cabeça", "Corpo", "Braço direito", "Braço esquerdo", "Base")
    for n in expected:
        assert n in names
    assert win.seg_panel.parts.count() == len(names)

    # nova cor "Vaso": pinta com o pincel no vaso (na mão direita, lado -X)
    mesh = win._painter.mesh
    c = mesh.triangles_center
    lo, hi = mesh.bounds
    vase = np.nonzero((c[:, 0] < lo[0] + 0.07 * (hi[0] - lo[0])) & (c[:, 2] < lo[2] + 0.4 * (hi[2] - lo[2])))[0]
    assert len(vase)
    win.seg_panel.parts.setCurrentRow(0)
    win._seg_add_part()
    new = win.seg_panel.current_part()
    assert seg.parts[new].name.startswith("Parte")
    win._seg_rename_part(new, "Vaso")
    win._painter.begin_stroke()
    win._apply_paint(vase)
    win._paint_release()
    assert (seg.labels == new).sum() == len(vase)
    # desfazer / refazer a pincelada
    win._seg_history(undo=True)
    assert (win._painter.seg.labels == new).sum() == 0
    win._seg_history(undo=False)
    assert (win._painter.seg.labels == new).sum() == len(vase)

    # ferramentas reais: pincel no centro da tela e retângulo
    win.seg_panel.set_tool("pincel")
    w, h = win.viewport.plotter.renderer.GetSize()
    face, pt = win.viewport.pick_paint(w // 2, h // 2)
    assert face is not None
    before = win._painter.seg.labels.copy()
    win.seg_panel.parts.setCurrentRow(new)
    win._paint_press(face, pt)
    win._paint_release()
    assert (win._painter.seg.labels != before).any()
    win._seg_history(undo=True)
    win._paint_polygon([(w // 2 - 20, h // 2 - 20), (w // 2 + 20, h // 2 - 20), (w // 2 + 20, h // 2 + 20),
                        (w // 2 - 20, h // 2 + 20)])
    assert (win._painter.seg.labels != before).any()
    win._seg_history(undo=True)

    # cliques seguidos com o pincel inteligente (soltura perdida) não travam o cursor
    win.seg_panel.set_tool("inteligente")
    iren = win.viewport.plotter.iren.interactor
    def ev(name, x, y):
        iren.SetEventInformation(x, y, 0, 0, chr(0), 1 if name == "LeftButtonPressEvent" else 0, None)
        iren.InvokeEvent(name)
    ev("LeftButtonPressEvent", w // 2, h // 2)
    ev("LeftButtonPressEvent", w // 2, h // 2)  # segundo clique sem a soltura do primeiro
    ev("LeftButtonReleaseEvent", w // 2, h // 2)
    assert win.viewport._stroke is None
    assert iren.GetInteractorStyle() is win.viewport._paint_style  # o duplo clique não troca o pincel
    for dx in (0, 15):
        ev("MouseMoveEvent", w // 2 + dx, h // 2)
        win.viewport._paint_tick()
    p0 = np.array(win.viewport._cursor_actor.GetPosition())
    ev("MouseMoveEvent", w // 2 - 15, h // 2 + 10)
    win.viewport._paint_tick()
    assert not np.allclose(p0, win.viewport._cursor_actor.GetPosition())  # o cursor segue o mouse
    while win._painter.undo_stack and (win._painter.seg.labels != before).any():
        win._seg_history(undo=True)

    # ferramenta Contorno: o contorno aparece ao passar o mouse; clique marca o limite; Esc cancela
    win.seg_panel.set_tool("contorno")
    assert win.seg_panel.contour_tip.isVisible()
    face, pt = win.viewport.pick_paint(w // 2, h // 2)
    win._contour_hover(face, pt)
    qtbot.waitUntil(lambda: win._contour_last is not None, timeout=20000)
    if win._contour_last[1] is not None:
        assert "contour-hover" in win.viewport.plotter.actors
        win._paint_press(face, pt)
        qtbot.waitUntil(lambda: not win._contour_working, timeout=20000)
        assert win._contour_pin is not None and "contour-pin" in win.viewport.plotter.actors
        assert "Passo 2" in win.seg_panel.contour_msg.text()
        # segundo clique: outro limite horizontal, um pouco abaixo; pinta ou avisa (nunca fica mudo)
        c0 = win._contour_pin
        before2 = win._painter.seg.labels.copy()
        p2 = c0.origin - np.array([0, 0, 0.08 * win._painter._diag])
        _, f2 = win._painter.tree.query(p2)
        pt2 = win._painter.centers[f2]
        win._contour_last = None
        win._paint_press(int(f2), pt2)
        qtbot.waitUntil(lambda: not win._contour_working, timeout=20000)
        msg = win.seg_panel.contour_msg.text()
        assert (win._painter.seg.labels != before2).any() or "⚠" in msg
        win._contour_reset()
        assert win._contour_pin is None and "contour-pin" not in win.viewport.plotter.actors
        assert "Passo 1" in win.seg_panel.contour_msg.text()
        # a linha padrão é horizontal: todos os pontos na mesma altura
        assert abs(c0.normal[2]) > 0.999
        # trocar a direção/inclinação recalcula a linha sob o mouse
        win.seg_panel.contour_tilt.setValue(20)
        qtbot.waitUntil(lambda: win._contour_last is not None and not win._contour_busy, timeout=20000)
        if win._contour_last[1] is not None:
            assert abs(win._contour_last[1].normal[2]) < 0.99
        win.seg_panel.contour_tilt.setValue(0)
    # pela tela: o movimento do mouse gera o pedido de contorno
    ev("MouseMoveEvent", w // 2 + 5, h // 2)
    win.viewport._paint_tick()
    wait_idle(qtbot, win)
    win.seg_panel.set_tool("pincel")
    assert not win.seg_panel.contour_tip.isVisible() and win._contour_last is None

    # cancelar não muda nada
    saved_labels = win._painter.seg.labels.copy()
    win.cancel_parts()
    assert len(win.doc.parts) == 1 and not win.viewport.in_paint_mode
    del saved_labels

    # de novo, com a cor do vaso, e separa
    win.start_parts()
    wait_idle(qtbot, win)
    seg = win._painter.seg
    idx = seg.add_part("Vaso")
    win._painter.begin_stroke()
    win._painter.paint(vase, idx)
    win.ask_split_notes = lambda notes: True
    win.seg_panel.then_connectors.setChecked(True)
    win.confirm_parts()
    wait_idle(qtbot, win)
    names = [p.name for p in win.doc.parts]
    assert "Cabeça" in names and "Vaso" in names and "Base" in names
    assert all(p.mesh.is_watertight for p in win.doc.parts)
    # com a IA são menos peças (braços no corpo, pernas juntas): cabeça, pernas, base e vaso
    assert len(win.doc.state.valid_joints()) >= (4 if ai_on else 5)
    assert win.conn_dock.isVisible()

    # encaixes em várias ligações de uma vez; o usuário escolhe quais
    joints = win.doc.state.valid_joints()
    checked = win.conn_panel.checked_joints()
    assert len(checked) >= 3, checked
    skip = checked[0]
    lst = win.conn_panel.joints  # como o usuário: clica na caixinha
    lst.item(win.conn_panel._joint_ids.index(skip)).setCheckState(Qt.Unchecked)
    assert skip not in win.conn_panel.checked_joints()
    want = win.conn_panel.checked_joints()
    win.build_connectors()
    wait_idle(qtbot, win)
    assert win.conn_panel.apply_btn.isEnabled(), win.conn_panel.checks.text()
    ok = win._conn_build[3]
    assert len(ok) >= 2
    win.apply_connectors()
    done = {j["id"] for j in win.doc.state.valid_joints() if j.get("encaixe")}
    assert done == set(ok) and skip not in done
    assert all(p.mesh.is_watertight for p in win.doc.parts)
    assert len(win.doc.parts) == len({j["a"] for j in joints} | {j["b"] for j in joints})
    win.undo()  # um único passo desfaz todas
    assert not any(j.get("encaixe") for j in win.doc.state.valid_joints())
    del want
    win.close_connectors()
    win.undo()
    assert len(win.doc.parts) == 1


@pytest.mark.skipif(not __import__("partsmaker3d.segmentation.sam", fromlist=["x"]).available(),
                    reason="modelo da IA não instalado (assets/models)")
def test_parts_ai_click(win, qtbot, models):
    win.ask_import_options = lambda r, reps: ImportOptions()
    win.open_model(str(models / "funko_cabelo_base.stl"))
    wait_idle(qtbot, win)
    win.start_parts()
    wait_idle(qtbot, win)
    assert getattr(win._painter, "ai", None) is not None
    assert win.seg_panel.tool_buttons["ia"].isVisibleTo(win.seg_panel)
    win.seg_panel.set_tool("ia")
    mesh = win._painter.mesh
    face = int(np.argmax(mesh.triangles_center[:, 2]))  # topo da cabeça
    win._seg_add_part()
    new = win.seg_panel.current_part()
    win._paint_press(face, mesh.triangles_center[face])
    qtbot.waitUntil(lambda: not win._ai_working, timeout=60000)
    got = win._painter.seg.labels == new
    assert got[face] and 0 < got.sum() < 0.7 * len(got)
    win._seg_history(undo=True)
    assert (win._painter.seg.labels == new).sum() == 0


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


def test_base_fit_flow(win, qtbot, models):
    win.ask_import_options = lambda r, reps: ImportOptions(y_up_to_z_up=True, target_height_mm=100)
    win.open_model(str(models / "boneco_teste.glb"))
    wait_idle(qtbot, win)
    fig = win.doc.parts[0]
    win.selected = [fig.id]
    win.start_base()
    p = win.base_panel
    assert p.fit_box.isVisible() and p.seat.isChecked()
    p.pocket.setChecked(True)
    p.pins.setChecked(True)
    p.off_x.setValue(2.0)
    qtbot.wait(300)
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: p.ok_btn.isEnabled(), timeout=20000)
    assert "Rebaixo" in p.info.text() and "pino" in p.info.text()
    win.confirm_base()
    wait_idle(qtbot, win)
    base = win.doc.parts[1]
    f = win.doc.state.part(fig.id)
    assert f.fit_source is not None and f.mesh.is_watertight and base.mesh.is_watertight
    spec = base.params["spec"]
    assert spec["pocket"] and spec["pins"] and spec["target_id"] == fig.id
    assert abs(spec["center"][0] - (fig.bounds[0][0] + fig.bounds[1][0]) / 2 - 2.0) < 1e-6
    win.undo()  # um passo desfaz a base e os furos
    assert len(win.doc.parts) == 1 and win.doc.parts[0].fit_source is None


def test_parts_by_file_colors(win, qtbot, tmp_path):
    """Arquivo colorido: a pintura inicial segue as cores e cada bloco de cor vira uma peça."""
    from test_colors import _doll
    mesh, rgb = _doll()
    path = tmp_path / "colorido.ply"
    trimesh.Trimesh(mesh.vertices, mesh.faces, face_colors=np.c_[rgb, np.full(len(rgb), 255)],
                    process=False).export(path)
    win.ask_import_options = lambda r, reps: ImportOptions()
    win.open_model(str(path))
    wait_idle(qtbot, win)
    assert win.doc.parts[0].colors is not None
    # as cores do arquivo aparecem na tela (não fica tudo cinza); o botão Cores liga/desliga
    pid = win.doc.parts[0].id
    assert pid in win.viewport._file_colored
    win.a_file_colors.trigger()
    assert pid not in win.viewport._file_colored
    win.a_file_colors.trigger()
    assert pid in win.viewport._file_colored
    win.start_parts()
    wait_idle(qtbot, win, timeout=120)
    assert win.seg_panel.color_box.isVisibleTo(win.seg_panel)
    assert [p.name for p in win._painter.seg.parts] == ["Pele 1", "Azul", "Pele 2"]
    # "pela forma" troca para a identificação geométrica e volta
    win.seg_panel.suggest_mode.setCurrentIndex(win.seg_panel.suggest_mode.findData("forma"))
    win._seg_resuggest()
    wait_idle(qtbot, win, timeout=120)
    assert "Azul" not in [p.name for p in win._painter.seg.parts]
    win.seg_panel.suggest_mode.setCurrentIndex(win.seg_panel.suggest_mode.findData("cores"))
    win._seg_resuggest()
    wait_idle(qtbot, win, timeout=120)
    assert len(win._painter.seg.parts) == 3
    win.ask_split_notes = lambda notes: True
    win.seg_panel.then_connectors.setChecked(False)
    win.confirm_parts()
    wait_idle(qtbot, win, timeout=120)
    assert sorted(p.name for p in win.doc.parts) == ["Azul", "Pele 1", "Pele 2"]
    assert all(p.mesh.is_watertight and p.colors is not None for p in win.doc.parts)
