"""Janela principal do PartsMaker 3D."""
from __future__ import annotations

import logging
import os

import numpy as np

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QComboBox, QDockWidget, QFileDialog, QLabel,
    QMainWindow, QMessageBox, QProgressBar, QToolBar,
)

from .. import APP_NAME
from ..core.mesh_export import check_for_export, export_project_folder
from ..core.mesh_import import FILE_FILTER, load_model
from ..core.mesh_repair import RepairOptions
from ..core.mesh_validation import analyze_mesh
from ..core.part import Part
from ..core.units import Unit, format_dims_compact as format_dims, format_length
from ..project import operations as ops
from ..project.document import Document
from ..project.project_manager import PROJECT_EXT, PROJECT_FILTER, ProjectError, open_project, save_project
from . import theme
from .dialogs import (
    AboutDialog, ExportDialog, ImportAssistantDialog, ProfilesDialog, RepairResultDialog, SizeDialog,
)
from .connector_panel import ConnectorPanel
from .base_panel import BasePanel
from .cut_panel import CutPanel
from .segment_panel import SegmentPanel
from .panels import HistoryPanel, PartsPanel, ReportPanel, RightPanel, ToolsPanel
from .viewport import Viewport
from .workers import run_task

log = logging.getLogger(__name__)

MODEL_EXTS = (".stl", ".obj", ".glb", ".gltf", ".ply", ".3mf")


def _safe_cut(part, plane, repair_first=False):
    """Executa o corte em segundo plano; devolve CutError em vez de lançar."""
    from ..cutting.plane_cut import CutError
    repairs = []
    try:
        if repair_first:
            repairs = ops.compute_repairs([part], RepairOptions())
            if repairs[0].changed:
                part = part.with_(mesh=repairs[0].mesh)
            else:
                repairs = []
        return repairs, ops.compute_cut(part, plane)
    except CutError as exc:
        if repair_first:
            exc.needs_repair = False
        return exc


def _cfg_sig(cfg):
    """Assinatura de um encaixe para comparar (ignora ruído de arredondamento dos campos)."""
    def r(v):
        if isinstance(v, float):
            return round(v, 2) + 0.0
        if isinstance(v, dict):
            return {k: r(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [r(x) for x in v]
        return v
    return r(cfg.to_dict())


def _prepare_segmentation(mesh, colors=None, options=None):
    """Segundo plano: malha para pintar (triângulos compridos divididos) + identificação automática.

    Se a peça veio de um arquivo colorido, a sugestão padrão é pelas cores: cada bloco de cor vira uma parte.
    """
    from ..segmentation.auto import propose
    from ..segmentation.labels import paint_mesh
    from ..segmentation.brush import Painter
    pm = paint_mesh(mesh)
    options = options or {}
    if colors is not None and options.get("mode", "cores") == "cores":
        from ..segmentation.color_parts import propose_by_color
        seg = propose_by_color(pm, colors, max_diff=options.get("max_diff", 22.0),
                               min_percent=options.get("min_percent", 0.5))
        painter = Painter(pm, seg)
        if _ai_available():  # o Clique IA continua disponível para ajustes
            try:
                from ..segmentation.ai import AiViews
                painter.ai = AiViews(pm)
            except Exception:  # noqa: BLE001
                log.exception("IA indisponível; seguindo só com as cores")
        return painter
    geo = propose(pm)
    if _ai_available():
        # a IA olha o modelo de vários ângulos e confere as partes já na primeira sugestão
        try:
            from ..segmentation.ai import AiViews, ai_suggest
            ai = AiViews(pm)
            painter = Painter(pm, ai_suggest(ai, geo))
            painter.ai = ai
            return painter
        except Exception:  # noqa: BLE001
            log.exception("IA falhou; seguindo só com a geometria")
    return Painter(pm, geo)  # o Painter (vizinhança das faces) também é montado aqui, fora da tela


def _ai_available() -> bool:
    try:
        from ..segmentation import sam
        return sam.available()
    except Exception:  # noqa: BLE001
        return False


def _safe_split(mesh, seg):
    from ..cutting.plane_cut import CutError
    from ..segmentation.label_cut import split_by_labels
    try:
        return split_by_labels(mesh, seg)
    except CutError as exc:
        return exc


def _safe_base(spec, figure=None):
    """Gera a base em segundo plano; devolve BaseError em vez de lançar."""
    from ..bases.base_builder import BaseError
    try:
        return ops.compute_base(spec, figure)
    except BaseError as exc:
        return exc


def load_and_analyze(path: str):
    result = load_model(path)
    reports = [analyze_mesh(m.mesh, m.name) for m in result.meshes]
    return result, reports


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("PartsMaker3D", "PartsMaker3D")
        self.doc = Document()
        self.selected: list[str] = []
        self._report_cache: dict[str, tuple[int, object]] = {}
        self._busy = False
        self._pending_reports = False
        self._closed = False
        self.resize(1440, 880)
        self.setWindowIcon(theme.icon("app"))
        self.setAcceptDrops(True)

        self.viewport = Viewport(self)
        self.setCentralWidget(self.viewport)
        self.viewport.part_clicked.connect(self._on_viewport_click)

        self._create_actions()
        self._create_toolbars()
        self._create_menus()
        self._create_docks()
        self._create_statusbar()
        self.display_unit = Unit.parse(self.settings.value("display_unit", "mm"))
        self.unit_combo.setCurrentIndex(list(Unit).index(self.display_unit))
        self.refresh(reset_camera=True)

    # ================================================================ ações
    def _act(self, name, text, icon=None, shortcut=None, tip=None, slot=None, enabled=True, checkable=False):
        a = QAction(theme.icon(icon) if icon else theme.icon(""), text, self)
        a.setObjectName(name)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        tip_text = tip or text
        if shortcut:
            tip_text += f"  ({QKeySequence(shortcut).toString(QKeySequence.NativeText)})"
        a.setToolTip(tip_text)
        a.setStatusTip(tip or text)
        a.setCheckable(checkable)
        if slot:
            a.triggered.connect(slot)
        a.setEnabled(enabled)
        self.addAction(a)
        return a

    def _create_actions(self):
        A = self._act
        self.a_new = A("new", "Novo projeto", "new", "Ctrl+N", "Começar um projeto vazio", self.new_project)
        self.a_open = A("open", "Abrir", "open", "Ctrl+O",
                        "Abrir um modelo 3D (STL, OBJ, GLB…) ou um projeto .pm3d", self.open_dialog)
        self.a_save = A("save", "Salvar projeto", "save", "Ctrl+S", "Salvar o projeto (.pm3d)", self.save)
        self.a_save_as = A("save_as", "Salvar como…", "save", "Ctrl+Shift+S", "Salvar o projeto com outro nome",
                           self.save_as)
        self.a_undo = A("undo", "Desfazer", "undo", "Ctrl+Z", "Desfazer a última operação", self.undo)
        self.a_redo = A("redo", "Refazer", "redo", "Ctrl+Y", "Refazer a operação desfeita", self.redo)
        self.a_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.a_import = A("import", "Importar", "import", "Ctrl+I",
                          "Adicionar outro modelo a este projeto", self.import_dialog)
        self.a_export = A("export", "Exportar", "export", "Ctrl+E",
                          "Exportar as peças em STL/3MF/OBJ prontas para o fatiador", self.export_dialog)
        self.a_quit = A("quit", "Sair", None, "Ctrl+Q", "Fechar o programa", self.close)

        self.a_select = A("select", "Seleção", "select", None,
                          "Clique numa peça no visualizador ou na lista para selecioná-la", checkable=True)
        self.a_select.setChecked(True)
        self.a_select.triggered.connect(lambda: self.a_select.setChecked(True))
        self.a_analyze = A("analyze", "Analisar malha", "analyze", "Ctrl+M",
                           "Verificar buracos, normais e outros problemas de impressão", self.analyze)
        self.a_repair = A("repair", "Corrigir malha", "repair", "Ctrl+R",
                          "Corrigir automaticamente as peças selecionadas (ou todas)", self.repair)
        self.a_split = A("split", "Separar componentes", "components", None,
                         "Separar partes que não estão ligadas entre si em peças independentes",
                         self.split_components)
        self.a_upright = A("upright", "Deixar em pé (Y→Z)", "upright", None,
                           "Girar 90° para converter Y para cima (GLB) em Z para cima (fatiador)",
                           lambda: self._rotate("x", 90))
        self.a_rot_x = A("rot_x", "Girar 90° em X", "rotate", None, "Girar a seleção 90° no eixo X",
                         lambda: self._rotate("x", 90))
        self.a_rot_y = A("rot_y", "Girar 90° em Y", "rotate", None, "Girar a seleção 90° no eixo Y",
                         lambda: self._rotate("y", 90))
        self.a_rot_z = A("rot_z", "Girar 90° em Z", "rotate", None, "Girar a seleção 90° no eixo Z",
                         lambda: self._rotate("z", 90))
        self.a_floor = A("floor", "Apoiar na mesa", "floor", None,
                         "Centralizar o modelo e apoiá-lo em Z = 0", self.place_on_floor)
        self.a_size = A("size", "Definir tamanho", "scale", None,
                        "Mudar a altura ou a unidade mantendo a proporção", self.set_size)
        self.a_restore = A("restore", "Restaurar original", "restore", None,
                           "Voltar ao modelo exatamente como foi importado (pode desfazer)",
                           self.restore_original)
        self.a_rename = A("rename", "Renomear peça", None, "F2", "Renomear a peça selecionada",
                          lambda: self.parts_panel.edit_selected())
        self.a_color = A("color", "Cor da peça…", None, None, "Mudar a cor de visualização", self.change_color)
        self.a_hide = A("hide", "Mostrar/ocultar", "eye", "H", "Mostrar ou ocultar as peças selecionadas",
                        self.toggle_hide)
        self.a_show_all = A("show_all", "Mostrar todas", "eye", "Alt+H", "Mostrar todas as peças",
                            self.show_all)
        self.a_delete = A("delete", "Excluir peça", "trash", "Del", "Excluir as peças selecionadas",
                          self.delete_selected)

        # Ferramentas de etapas futuras: visíveis, desativadas, com a etapa no tooltip.
        def future(name, text, icon, stage):
            a = A(name, text, icon, None, f"{text}: chega numa próxima etapa ({stage}).", enabled=False)
            a.setProperty("future", True)
            return a
        self.a_cut_plane = A("cut_plane", "Corte por plano", "cut", "C",
                             "Dividir a peça selecionada em duas com um plano de corte", self.start_cut)
        self.a_connectors = A("connectors", "Criar encaixes", "connector", "J",
                              "Criar pinos e cavidades entre as peças cortadas (sugestão automática)",
                              self.start_connectors)
        self.a_profiles = A("profiles", "Perfis de tolerância…", None, None,
                            "Folgas por material e peça de calibração", self.edit_profiles)
        self.a_explode = A("v_explode", "Explodir", "components", "X",
                           "Vista explodida: afasta as peças para ver como encaixam (só visual)",
                           self.toggle_explode, checkable=True)
        self.a_section = A("v_section", "Ver por dentro", "cut", "V",
                           "Vista em corte: corta o desenho ao meio para ver pinos e cavidades (só visual)",
                           self.toggle_section, checkable=True)
        self.a_base = A("base", "Base / Totem", "base", "B",
                        "Criar uma base ou um totem com textos em relevo ou gravados "
                        "(com uma base selecionada: editar)", self.start_base)
        self.a_parts = A("parts", "Separar em partes", "brush", "K",
                         "Identifica cabeça, tronco, braços, pernas e base (ou usa as cores do arquivo colorido) e pinta cada parte de uma cor; "
                         "você confere, corrige com o pincel e separa", self.start_parts)

        self.a_front = A("v_front", "Frente", "view-front", "1", "Vista frontal", lambda: self._view("front"))
        self.a_side = A("v_side", "Lateral", "view-side", "3", "Vista lateral", lambda: self._view("side"))
        self.a_top = A("v_top", "Topo", "view-top", "7", "Vista superior", lambda: self._view("top"))
        self.a_iso = A("v_iso", "Isométrica", "view-iso", "0", "Vista isométrica", lambda: self._view("iso"))
        self.a_frame = A("v_frame", "Enquadrar", "frame", "F", "Enquadrar o modelo", self.viewport.frame)
        self.a_edges = A("v_edges", "Arestas", "edges", "W", "Mostrar a malha (arestas)",
                         self.viewport.set_show_edges, checkable=True)
        self.a_file_colors = A("v_file_colors", "Cores", "brush", "T",
                               "Mostrar as cores do arquivo (textura ou pintura) nas peças",
                               lambda on: self.viewport.set_show_file_colors(on, self.doc.parts), checkable=True)
        self.a_file_colors.setChecked(True)
        self.a_grid = A("v_grid", "Mesa", "grid", "G", "Mostrar a grade da mesa de impressão",
                        self.viewport.set_show_grid, checkable=True)
        self.a_grid.setChecked(True)
        self.a_rulers = A("v_rulers", "Medidas", "ruler", "R", "Mostrar réguas com as medidas em mm",
                          self.viewport.set_show_rulers, checkable=True)
        self.a_about = A("about", "Sobre", None, None, "Sobre o PartsMaker 3D", lambda: AboutDialog(self).exec())
        self.a_logs = A("logs", "Abrir pasta de logs", None, None, "Abrir a pasta com os registros de erros",
                        self.open_logs)

        self.doc_actions = [self.a_parts, self.a_connectors, self.a_cut_plane, self.a_analyze, self.a_repair, self.a_split, self.a_upright, self.a_rot_x,
                            self.a_rot_y, self.a_rot_z, self.a_floor, self.a_size, self.a_export,
                            self.a_hide, self.a_show_all]
        self.sel_actions = [self.a_rename, self.a_color, self.a_delete]

    def _create_toolbars(self):
        tb = QToolBar("Principal", self)
        tb.setObjectName("tb_main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        for a in (self.a_new, self.a_open, self.a_save, None, self.a_undo, self.a_redo, None,
                  self.a_import, self.a_export, None, self.a_cut_plane, self.a_parts, self.a_connectors,
                  self.a_base):
            tb.addSeparator() if a is None else tb.addAction(a)
        self.addToolBar(Qt.TopToolBarArea, tb)
        vt = QToolBar("Visualização", self)
        vt.setObjectName("tb_view")
        vt.setMovable(False)
        vt.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        for a in (self.a_front, self.a_side, self.a_top, self.a_iso, self.a_frame, None,
                  self.a_file_colors, self.a_edges, self.a_grid, self.a_rulers, None, self.a_explode,
                  self.a_section):
            vt.addSeparator() if a is None else vt.addAction(a)
        self.addToolBar(Qt.TopToolBarArea, vt)

    def _create_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&Arquivo")
        for a in (self.a_new, self.a_open, self.a_import, None, self.a_save, self.a_save_as, None,
                  self.a_export, None, self.a_quit):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Editar")
        for a in (self.a_undo, self.a_redo, None, self.a_rename, self.a_color, self.a_hide,
                  self.a_show_all, self.a_delete):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Ferramentas")
        for a in (self.a_analyze, self.a_repair, self.a_split, None, self.a_upright, self.a_rot_x,
                  self.a_rot_y, self.a_rot_z, self.a_floor, self.a_size, self.a_restore, None,
                  self.a_parts, self.a_cut_plane, None, self.a_connectors, self.a_profiles, None,
                  self.a_base):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Visualizar")
        for a in (self.a_front, self.a_side, self.a_top, self.a_iso, self.a_frame, None,
                  self.a_file_colors, self.a_edges, self.a_grid, self.a_rulers, None, self.a_explode,
                  self.a_section):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("Aj&uda")
        m.addAction(self.a_logs)
        m.addAction(self.a_about)

    def _create_docks(self):
        groups = [
            ("Seleção", [self.a_select]),
            ("Malha", [self.a_analyze, self.a_repair]),
            ("Posição e tamanho", [self.a_upright, self.a_rot_z, self.a_floor, self.a_size, self.a_restore]),
            ("Separação", [self.a_parts, self.a_cut_plane, self.a_split]),
            ("Encaixes e montagem", [self.a_connectors, self.a_explode, self.a_section]),
            ("Bases e textos", [self.a_base]),
        ]
        self.tools_panel = ToolsPanel(groups)
        left = QDockWidget("Ferramentas", self)
        left.setObjectName("dock_tools")
        left.setWidget(self.tools_panel)
        left.setFeatures(QDockWidget.DockWidgetMovable)
        left.setMinimumWidth(210)
        self.addDockWidget(Qt.LeftDockWidgetArea, left)

        self.tools_dock = left
        self.cut_panel = CutPanel()
        self.cut_dock = QDockWidget("Corte por plano", self)
        self.cut_dock.setObjectName("dock_cut")
        self.cut_dock.setWidget(self.cut_panel)
        self.cut_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.cut_dock.setMinimumWidth(300)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.cut_dock)
        self.cut_dock.hide()
        self.cut_panel.plane_changed.connect(self._on_cut_plane)
        self.cut_panel.preview_toggled.connect(lambda _on: self._schedule_cut_preview())
        self.cut_panel.confirmed.connect(self.confirm_cut)
        self.cut_panel.cancelled.connect(self.cancel_cut)
        self.viewport.plane_moved.connect(self._on_widget_plane)
        self._cut_target: str | None = None
        self._cut_plane = None
        self._cut_timer = QTimer(self)
        self._cut_timer.setSingleShot(True)
        self._cut_timer.setInterval(40)
        self._cut_timer.timeout.connect(self._update_cut_preview)

        self.conn_panel = ConnectorPanel()
        self.conn_dock = QDockWidget("Encaixes", self)
        self.conn_dock.setObjectName("dock_connectors")
        self.conn_dock.setWidget(self.conn_panel)
        self.conn_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.conn_dock.setMinimumWidth(340)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.conn_dock)
        self.conn_dock.hide()
        self.conn_panel.joint_selected.connect(self._select_joint)
        self.conn_panel.config_changed.connect(self._on_conn_config)
        self.conn_panel.selection_changed.connect(self._on_joint_checks)
        self.conn_panel.build_requested.connect(self.build_connectors)
        self.conn_panel.apply_requested.connect(self.apply_connectors)
        self.conn_panel.remove_requested.connect(self.remove_connectors)
        self.conn_panel.profiles_requested.connect(self.edit_profiles)
        self.conn_panel.closed.connect(self.close_connectors)
        self._conn_joint: str | None = None
        self._conn_build = None  # (configs, estado final, resultados, aprovadas) do último "Gerar e validar"
        self._conn_cfgs: dict = {}
        self._conn_info: dict = {}
        self._conn_checked = None
        self._analysis_cache: dict[tuple, object] = {}

        self.seg_panel = SegmentPanel()
        self.seg_dock = QDockWidget("Separar em partes", self)
        self.seg_dock.setObjectName("dock_segment")
        self.seg_dock.setWidget(self.seg_panel)
        self.seg_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.seg_dock.setMinimumWidth(330)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.seg_dock)
        self.seg_dock.hide()
        sp = self.seg_panel
        sp.tool_changed.connect(self._seg_tool_changed)
        sp.part_added.connect(self._seg_add_part)
        sp.part_removed.connect(self._seg_remove_part)
        sp.part_renamed.connect(self._seg_rename_part)
        sp.part_recolored.connect(self._seg_recolor_part)
        sp.undo_requested.connect(lambda: self._seg_history(undo=True))
        sp.redo_requested.connect(lambda: self._seg_history(undo=False))
        sp.resuggest_requested.connect(self._seg_resuggest)
        sp.confirmed.connect(self.confirm_parts)
        sp.cancelled.connect(self.cancel_parts)
        vp = self.viewport
        vp.paint_pressed.connect(self._paint_press)
        vp.paint_dragged.connect(self._paint_drag)
        vp.paint_released.connect(self._paint_release)
        vp.polygon_drawn.connect(self._paint_polygon)
        vp.paint_hover.connect(self._contour_hover)
        esc = QShortcut(QKeySequence(Qt.Key_Escape), self.viewport)
        esc.activated.connect(lambda: self._painter is not None and self._contour_reset())
        self._contour_pin = None
        self._contour_last = None  # (ponto, contorno, tamanho) do último cálculo ao passar o mouse
        self._contour_busy = False
        self._contour_working = False  # clique em andamento
        self._contour_next = None
        self._contour_timer = QTimer(self)
        self._contour_timer.setSingleShot(True)
        self._contour_timer.setInterval(40)
        self._contour_timer.timeout.connect(self._contour_run)
        self._contour_req = None  # último (face, ponto) sob o mouse, para refazer ao mudar a direção
        sp.contour_dir.currentIndexChanged.connect(lambda *_: self._contour_dir_changed())
        sp.contour_tilt.valueChanged.connect(lambda *_: self._contour_dir_changed())
        sp.contour_tip.toggled.connect(lambda *_: self._contour_step_msg())
        for key, step in (("[", -5), ("]", 5)):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(lambda step=step: self._contour_tilt_step(step))
        self._seg_target: str | None = None
        self._painter = None

        self.base_panel = BasePanel()
        self.base_dock = QDockWidget("Base / Totem", self)
        self.base_dock.setObjectName("dock_base")
        self.base_dock.setWidget(self.base_panel)
        self.base_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.base_dock.setMinimumWidth(330)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.base_dock)
        self.base_dock.hide()
        self.base_panel.spec_changed.connect(self._on_base_spec)
        self.base_panel.confirmed.connect(self.confirm_base)
        self.base_panel.cancelled.connect(self.cancel_base)
        self._base_mode = False
        self._base_edit_id: str | None = None
        self._base_gen = 0

        self.parts_panel = PartsPanel()
        self.parts_panel.selection_changed.connect(self._on_list_selection)
        self.parts_panel.visibility_toggled.connect(self._on_visibility)
        self.parts_panel.renamed.connect(self._on_rename)
        self.report_panel = ReportPanel(self.a_analyze, self.a_repair)
        self.history_panel = HistoryPanel()
        self.right = RightPanel(self.parts_panel, self.report_panel, self.history_panel)
        right = QDockWidget("Projeto", self)
        right.setObjectName("dock_project")
        right.setWidget(self.right)
        right.setFeatures(QDockWidget.DockWidgetMovable)
        right.setMinimumWidth(360)
        self.addDockWidget(Qt.RightDockWidgetArea, right)

    def _create_statusbar(self):
        sb = self.statusBar()
        self.lbl_parts = QLabel()
        self.lbl_dims = QLabel()
        self.lbl_state = QLabel()
        self.lbl_alerts = QLabel()
        self.unit_combo = QComboBox()
        for u in Unit:
            self.unit_combo.addItem(u.value, u)
        self.unit_combo.setToolTip("Unidade de exibição das medidas (as peças são sempre exportadas em mm)")
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(160)
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        # widgets permanentes: continuam visíveis enquanto mensagens temporárias aparecem à esquerda
        for w in (self.progress, self.lbl_parts, self.lbl_dims, QLabel("Unidade:"), self.unit_combo,
                  self.lbl_state, self.lbl_alerts):
            sb.addPermanentWidget(w)

    # ============================================================ atualização
    def refresh(self, reset_camera: bool = False):
        parts = self.doc.parts
        ids = {p.id for p in parts}
        self.selected = [s for s in self.selected if s in ids]
        self.viewport.set_parts(parts, self.selected, reset_camera=reset_camera)
        self.parts_panel.set_parts(parts, self.selected, self.display_unit)
        self.history_panel.set_history(self.doc.history.labels())
        self._update_actions()
        self._update_title()
        self._update_status_static()
        self._update_empty_hint()
        self._request_reports()

    def _update_empty_hint(self):
        p = self.viewport.plotter
        p.remove_actor("empty-hint", render=False)
        if not self.doc.parts:
            p.add_text("Arraste um modelo 3D para cá\nou clique em Abrir (Ctrl+O)", position="upper_edge",
                       font_size=14, color="#9aa3b2", name="empty-hint")
        p.render()

    def _update_title(self):
        name = self.doc.name or "Sem título"
        self.setWindowTitle(f"{'● ' if self.doc.dirty else ''}{name} - {APP_NAME}")

    def _update_actions(self):
        has = bool(self.doc.parts)
        busy = (self._busy or getattr(self, "_cut_target", None) is not None
                or getattr(self, "_conn_joint", None) is not None
                or getattr(self, "_seg_target", None) is not None
                or getattr(self, "_base_mode", False))
        for a in self.doc_actions:
            a.setEnabled(has and not busy)
        for a in self.sel_actions:
            a.setEnabled(bool(self.selected) and not busy)
        self.a_restore.setEnabled(bool(self.doc.original_parts) and not busy)
        self.a_base.setEnabled(not busy)
        h = self.doc.history
        self.a_undo.setEnabled(h.can_undo() and not busy)
        self.a_redo.setEnabled(h.can_redo() and not busy)
        self.a_undo.setText(f"Desfazer: {h.undo_label()}" if h.can_undo() else "Desfazer")
        self.a_redo.setText(f"Refazer: {h.redo_label()}" if h.can_redo() else "Refazer")
        self.a_undo.setIconText("Desfazer")
        self.a_redo.setIconText("Refazer")
        self.a_undo.setToolTip(self.a_undo.text() + " (Ctrl+Z)")
        self.a_redo.setToolTip(self.a_redo.text() + " (Ctrl+Y)")
        for a in (self.a_new, self.a_open, self.a_import, self.a_save, self.a_save_as):
            a.setEnabled(not busy)
        self.a_save.setEnabled(not busy and has)
        self.a_save_as.setEnabled(not busy and has)

    def _update_status_static(self):
        parts = self.doc.parts
        visible = sum(1 for p in parts if p.visible)
        self.lbl_parts.setText(f"Peças: {len(parts)}" + (f" ({visible} visíveis)" if visible != len(parts) else ""))
        self.lbl_dims.setText("Dimensões: " + (format_dims(self.doc.state.extents(), self.display_unit)
                                               if parts else "—"))

    def _target_parts(self) -> list[Part]:
        """Peças selecionadas, ou todas se nada estiver selecionado."""
        sel = [p for p in self.doc.parts if p.id in self.selected]
        return sel or list(self.doc.parts)

    # --------------------------------------------------- relatórios de malha
    def _request_reports(self):
        parts = list(self.doc.parts)
        missing = [p for p in parts if self._report_cache.get(p.id, (None,))[0] != id(p.mesh)]
        if not missing:
            self._show_reports()
            return
        if self._pending_reports:
            return
        self._pending_reports = True
        self.lbl_state.setText("Malha: analisando…")

        def work(items):
            return [(p.id, id(p.mesh), analyze_mesh(p.mesh, p.name)) for p in items]

        def done(results):
            self._pending_reports = False
            if self._closed:
                return
            for pid, mid, rep in results:
                self._report_cache[pid] = (mid, rep)
            self._request_reports()

        run_task(work, missing, on_done=done, on_error=lambda *_: setattr(self, "_pending_reports", False))

    def report_for(self, part):
        entry = self._report_cache.get(part.id)
        if entry and entry[0] == id(part.mesh):
            rep = entry[1]
            rep.name = part.name
            return rep
        return None

    def _show_reports(self):
        parts = list(self.doc.parts)
        reports = [self.report_for(p) for p in parts]
        reports = [r for r in reports if r is not None]
        shown = [self.report_for(p) for p in self._target_parts()]
        self.report_panel.set_reports([r for r in shown if r is not None])
        sel = self.doc.state.part(self.selected[0]) if len(self.selected) == 1 else None
        if sel is None and len(parts) == 1:
            sel = parts[0]
        self.parts_panel.show_properties(sel, self.report_for(sel) if sel else None, self.display_unit)
        if not parts:
            self.lbl_state.setText("Malha: —")
            self.lbl_alerts.setText("")
            return
        bad = [r for r in reports if not r.printable]
        warn = sum(r.problem_count for r in reports)
        if bad:
            self.lbl_state.setText(f"<span style='color:{theme.ERR}'>● Malha: {len(bad)} peça(s) precisam de correção</span>")
        else:
            self.lbl_state.setText(f"<span style='color:{theme.OK}'>● Malha: pronta para impressão</span>")
        self.lbl_alerts.setText(f"Alertas: {warn}" if warn else "")

    # ================================================================ ocupado
    def set_busy(self, message: str | None):
        self._busy = message is not None
        self.progress.setVisible(self._busy)
        if message:
            self.statusBar().showMessage(message)
            QApplication.setOverrideCursor(Qt.BusyCursor)
        else:
            self.statusBar().clearMessage()
            QApplication.restoreOverrideCursor()
        self._update_actions()

    def _error(self, title: str, message: str, detail: str | None = None):
        self.set_busy(None) if self._busy else None
        box = QMessageBox(QMessageBox.Warning, title, message, QMessageBox.Ok, self)
        if detail:
            box.setDetailedText(detail)
        box.exec()

    # ======================================================== arquivo/projeto
    def confirm_discard(self) -> bool:
        if not self.doc.dirty or not self.doc.parts:
            return True
        r = QMessageBox.question(
            self, "Alterações não salvas",
            f"O projeto “{self.doc.name}” tem alterações não salvas. Deseja salvar antes?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def _ready_to_switch(self) -> bool:
        """Antes de abrir/criar outro projeto: espera tarefas e sai dos modos (corte, encaixes, pintura)."""
        if self._busy:
            self.statusBar().showMessage("Aguarde a tarefa atual terminar.", 4000)
            return False
        self.cancel_parts()
        self.cancel_cut()
        self.close_connectors()
        return True

    def new_project(self):
        if not self._ready_to_switch() or not self.confirm_discard():
            return
        self.doc = Document()
        self.selected = []
        self._report_cache.clear()
        self.refresh(reset_camera=True)

    def _last_dir(self) -> str:
        return self.settings.value("last_dir", os.path.expanduser("~"))

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir modelo ou projeto", self._last_dir(),
            f"Modelos e projetos (*.stl *.obj *.glb *.gltf *.ply *.3mf *{PROJECT_EXT});;{PROJECT_FILTER};;{FILE_FILTER}")
        if path:
            self.open_path(path)

    def import_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Importar modelo", self._last_dir(), FILE_FILTER)
        if path:
            self.open_model(path, new_project=not self.doc.parts)

    def open_path(self, path: str):
        if not self._ready_to_switch():
            return
        self.settings.setValue("last_dir", os.path.dirname(path))
        if path.lower().endswith(PROJECT_EXT):
            self.open_project_file(path)
        else:
            if not self.confirm_discard():
                return
            self.open_model(path, new_project=True)

    def open_project_file(self, path: str):
        if not self._ready_to_switch() or not self.confirm_discard():
            return
        try:
            doc = open_project(path)
        except ProjectError as exc:
            self._error("Erro ao abrir projeto", str(exc))
            return
        self.doc = doc
        self.selected = []
        self._report_cache.clear()
        self.display_unit = doc.display_unit
        self.unit_combo.setCurrentIndex(list(Unit).index(doc.display_unit))
        self.refresh(reset_camera=True)
        self.statusBar().showMessage(f"Projeto aberto: {os.path.basename(path)}", 5000)

    def open_model(self, path: str, new_project: bool = True):
        if not self._ready_to_switch():
            return
        self.settings.setValue("last_dir", os.path.dirname(path))
        self.set_busy(f"Lendo {os.path.basename(path)}…")
        run_task(load_and_analyze, path,
                 on_done=lambda res: self._after_load(res, new_project),
                 on_error=lambda msg, tb: self._error("Não foi possível importar", msg, tb))

    def ask_import_options(self, result, reports):
        """Mostra o assistente. Retorna ImportOptions ou None (cancelado)."""
        dlg = ImportAssistantDialog(result, reports, self)
        return dlg.options() if dlg.exec() else None

    def _after_load(self, payload, new_project: bool):
        if self._closed:
            return
        result, reports = payload
        self.set_busy(None)
        options = self.ask_import_options(result, reports)
        if options is None:
            return
        offset = 0 if new_project else len(self.doc.parts)
        self.set_busy("Preparando o modelo" + (" e corrigindo a malha…" if options.repair else "…"))
        run_task(ops.prepare_import, result, options, offset, reports,
                 on_done=lambda outcome: self._finish_import(result, options, outcome, new_project),
                 on_error=lambda msg, tb: self._error("Falha ao preparar o modelo", msg, tb))

    def _finish_import(self, result, options, outcome, new_project: bool):
        if self._closed:
            return
        self.set_busy(None)
        if new_project:
            self.doc = Document()
            self._report_cache.clear()
            self.selected = []
        ops.apply_import(self.doc, result, options, outcome)
        for p, rr in zip(outcome.parts, outcome.repairs):
            self._report_cache[p.id] = (id(p.mesh), rr.after)
        self.refresh(reset_camera=True)
        if result.has_colors:
            self.statusBar().showMessage(f"{os.path.basename(result.path)} importado com cores. Use "
                                         "“Separar em partes” (K) para separar pelas cores.", 12000)
        else:
            self.statusBar().showMessage(f"{os.path.basename(result.path)} importado", 5000)
        if any(r.changed for r in outcome.repairs):
            self.show_repair_results(outcome.repairs)

    def show_repair_results(self, results):
        RepairResultDialog(results, self).exec()

    def save(self) -> bool:
        if not self.doc.path:
            return self.save_as()
        return self._save_to(self.doc.path)

    def save_as(self) -> bool:
        start = self.doc.path or os.path.join(self._last_dir(), (self.doc.name or "projeto") + PROJECT_EXT)
        path, _ = QFileDialog.getSaveFileName(self, "Salvar projeto", start, PROJECT_FILTER)
        if not path:
            return False
        return self._save_to(path)

    def _save_to(self, path: str) -> bool:
        self.doc.display_unit = self.display_unit
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            save_project(self.doc, path)
        except Exception as exc:  # noqa: BLE001 - qualquer falha vira aviso, nunca fecha o programa
            log.exception("falha ao salvar %s", path)
            self._error("Erro ao salvar", f"Não foi possível salvar o projeto: {exc}")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self._update_title()
        self.statusBar().showMessage(f"Projeto salvo: {path}", 5000)
        return True

    # ============================================================ exportação
    def export_dialog(self):
        if not self.doc.parts:
            return
        checks = check_for_export(self.doc.parts)
        default_dir = self.settings.value("export_dir", os.path.join(os.path.expanduser("~"), "Documents"))
        dlg = ExportDialog(self.doc.name or "Projeto", bool(self.selected), checks, default_dir, self)
        if not dlg.exec():
            return
        self.export_with(dlg.folder.text(), dlg.name.text() or "Projeto", dlg.fmt.currentData(),
                         dlg.mode.currentData(), dlg.only_visible.isChecked(),
                         bool(dlg.fix and dlg.fix.isChecked()))

    def export_with(self, folder, name, fmt, mode, only_visible=True, fix=True, show_result=True):
        if fix:
            bad_ids = {c.part_id for c in check_for_export(self.doc.parts) if not c.ok}
            bad = [p for p in self.doc.parts if p.id in bad_ids]
            if bad:
                repairs = ops.compute_repairs(bad, RepairOptions())
                ops.apply_repairs(self.doc, bad, repairs)
                self.refresh()
        parts = list(self.doc.parts)
        if mode == "selected":
            parts = [p for p in parts if p.id in self.selected]
        if only_visible:
            parts = [p for p in parts if p.visible]
        if not parts:
            self._error("Nada para exportar", "Nenhuma peça visível para exportar.")
            return None
        if mode == "single":
            import trimesh
            parts = [Part(name=f"{name}_completo", mesh=trimesh.util.concatenate([p.mesh for p in parts]))]
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            info = export_project_folder(self.doc, parts, folder, name, fmt)
        except (OSError, ValueError) as exc:
            self._error("Erro ao exportar", str(exc))
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self.settings.setValue("export_dir", folder)
        after = check_for_export(parts)
        still_bad = [c for c in after if not c.ok]
        if show_result:
            box = QMessageBox(self)
            box.setWindowTitle("Exportação concluída")
            box.setIcon(QMessageBox.Information if not still_bad else QMessageBox.Warning)
            text = f"{len(info['pieces'])} arquivo(s) exportado(s) em milímetros para:\n{info['root']}"
            if still_bad:
                text += "\n\nAtenção: " + " ".join(c.message() for c in still_bad)
            box.setText(text)
            open_btn = box.addButton("Abrir pasta", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Ok)
            box.exec()
            if box.clickedButton() is open_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(info["root"]))
        return info

    # ============================================================ operações
    def undo(self):
        if self._cut_target is not None or self._base_mode:
            return
        if self.doc.undo():
            self.refresh()

    def redo(self):
        if self._cut_target is not None or self._base_mode:
            return
        if self.doc.redo():
            self.refresh()

    def analyze(self):
        self.right.setCurrentWidget(self.report_panel)
        self._report_cache.clear()
        self._request_reports()

    def repair(self):
        targets = self._target_parts()
        if not targets:
            return
        self.set_busy("Corrigindo malha…")
        run_task(ops.compute_repairs, targets, RepairOptions(),
                 on_done=lambda results: self._finish_repair(targets, results),
                 on_error=lambda m, tb: self._error("Falha na correção", m, tb))

    def _finish_repair(self, targets, results):
        if self._closed:
            return
        self.set_busy(None)
        ops.apply_repairs(self.doc, targets, results)
        for p in self.doc.parts:
            for t, rr in zip(targets, results):
                if p.id == t.id:
                    self._report_cache[p.id] = (id(p.mesh), rr.after)
        self.refresh()
        self.show_repair_results(results)

    def split_components(self):
        targets = self._target_parts()
        total_new = 0
        for p in targets:
            n = ops.split_part_components(self.doc, p.id)
            total_new += n if n > 1 else 0
        if total_new == 0:
            QMessageBox.information(
                self, "Separar componentes",
                "Não há componentes desconectados: cada peça já é uma malha única e contínua.\n\n"
                "Para separar regiões ligadas (como cabeça e corpo), use “Separar em partes” ou o "
                "Corte por plano.")
            return
        self.refresh()
        self.statusBar().showMessage(f"{total_new} componentes separados em peças", 5000)

    def _rotate(self, axis, deg):
        targets = self._target_parts()
        ops.rotate(self.doc, [p.id for p in targets], axis, deg)
        self.refresh()
        self.viewport.frame()

    def place_on_floor(self):
        ops.place_on_floor(self.doc)
        self.refresh()
        self.viewport.frame()

    def set_size(self):
        targets = self._target_parts()
        import numpy as np
        lo = np.min([p.bounds[0] for p in targets], axis=0)
        hi = np.max([p.bounds[1] for p in targets], axis=0)
        dlg = SizeDialog(hi - lo, self)
        if not dlg.exec():
            return
        factor = dlg.factor_value()
        if abs(factor - 1.0) < 1e-12:
            return
        ops.scale_uniform(self.doc, [p.id for p in targets], factor, about=lo)
        self.refresh()
        self.viewport.frame()

    def restore_original(self):
        r = QMessageBox.question(self, "Restaurar original",
                                 "Substituir as peças atuais pelo modelo exatamente como foi importado?\n"
                                 "Você pode desfazer com Ctrl+Z.")
        if r == QMessageBox.Yes:
            ops.restore_original(self.doc)
            self.selected = []
            self.refresh(reset_camera=True)

    def change_color(self):
        part = self.doc.state.part(self.selected[0]) if self.selected else None
        if part is None:
            return
        from PySide6.QtGui import QColor
        c = QColorDialog.getColor(QColor.fromRgbF(*part.color), self, "Cor da peça")
        if c.isValid():
            for pid in self.selected:
                ops.set_color(self.doc, pid, (c.redF(), c.greenF(), c.blueF()))
            self.refresh()

    def toggle_hide(self):
        targets = self._target_parts()
        make_visible = not all(p.visible for p in targets)
        for p in targets:
            ops.set_visible(self.doc, p.id, make_visible)
        self.refresh()

    def show_all(self):
        for p in self.doc.parts:
            ops.set_visible(self.doc, p.id, True)
        self.refresh()

    def delete_selected(self):
        if not self.selected:
            return
        names = [p.name for p in self.doc.parts if p.id in self.selected]
        r = QMessageBox.question(self, "Excluir peças", "Excluir " + ", ".join(names) + "?\n(Ctrl+Z desfaz)")
        if r == QMessageBox.Yes:
            ops.delete_parts(self.doc, self.selected)
            self.selected = []
            self.refresh()

    def open_logs(self):
        from ..logging_setup import log_dir
        QDesktopServices.openUrl(QUrl.fromLocalFile(log_dir()))

    # ================================================================= corte
    def start_cut(self):
        if self._busy or not self.doc.parts:
            return
        if len(self.selected) == 1:
            part = self.doc.state.part(self.selected[0])
        elif len(self.doc.parts) == 1:
            part = self.doc.parts[0]
        else:
            QMessageBox.information(self, "Corte por plano",
                                    "Selecione uma peça (clique nela ou na lista) para cortar.")
            return
        if self.a_section.isChecked():
            self.toggle_section(False)
        self._cut_target = part.id
        self.selected = [part.id]
        self.parts_panel.select_ids(self.selected)
        self.viewport.set_selection([])
        self.tools_dock.hide()
        self.cut_dock.show()
        self.cut_dock.raise_()
        bounds = part.mesh.bounds
        from ..cutting.plane_cut import PlaneControls, plane_from_controls
        controls = PlaneControls(axis="z", position=float((bounds[0][2] + bounds[1][2]) / 2))
        self._cut_plane = plane_from_controls(bounds, controls)
        self.viewport.enter_cut_mode(part, self._cut_plane, self.doc.next_color())
        self.cut_panel.start(part.name, bounds, controls)
        self._update_actions()
        self.statusBar().showMessage("Posicione o plano e clique em Cortar (Enter). Esc cancela.")

    def _on_cut_plane(self, payload):
        plane, update_widget = payload
        self._cut_plane = plane
        if update_widget:
            self.viewport.set_cut_plane(plane)
        self._schedule_cut_preview()

    def _on_widget_plane(self, normal, origin):
        if self._cut_target is None:
            return
        from ..cutting.plane_cut import CutPlane
        if np.linalg.norm(normal) < 1e-9:
            return
        self.cut_panel.set_from_plane(CutPlane(tuple(origin), tuple(normal)))

    def _schedule_cut_preview(self):
        if self._cut_target is not None:
            self._cut_timer.start()

    def _update_cut_preview(self):
        if self._cut_target is None or self._cut_plane is None:
            return
        part = self.doc.state.part(self._cut_target)
        from ..cutting.plane_cut import section_extents, side_names
        plane = self._cut_plane
        self.viewport.update_cut_preview(plane, self.cut_panel.preview.isChecked())
        d = plane.signed_distance(part.mesh.vertices)
        if d.min() >= 0 or d.max() <= 0:
            self.cut_panel.set_info(f"<span style='color:{theme.WARN}'>O plano está fora da peça.</span>")
            self.cut_panel.ok_btn.setEnabled(False)
            return
        self.cut_panel.ok_btn.setEnabled(True)
        sec = section_extents(part.mesh, plane)
        pos, neg = side_names(plane)
        html = f"Vai gerar: <b>{part.name} - {pos}</b> e <b>{part.name} - {neg}</b>"
        if sec:
            html += (f"<br>Seção do corte: <b>{format_length(sec[0], self.display_unit)} × "
                     f"{format_length(sec[1], self.display_unit)}</b>")
        self.cut_panel.set_info(html)

    def _end_cut_mode(self):
        self._cut_timer.stop()
        self._cut_target = None
        self._cut_plane = None
        self.viewport.exit_cut_mode()
        self.cut_dock.hide()
        self.tools_dock.show()
        self.statusBar().clearMessage()
        self._update_actions()

    def cancel_cut(self):
        if self._cut_target is not None:
            self._end_cut_mode()
            self.viewport.set_selection(self.selected)

    def confirm_cut(self, repair_first: bool = False):
        if self._cut_target is None or self._cut_plane is None or self._busy:
            return
        part = self.doc.state.part(self._cut_target)
        plane = self._cut_plane
        self.set_busy("Cortando…")
        run_task(_safe_cut, part, plane, repair_first,
                 on_done=lambda res: self._finish_cut(part.id, res),
                 on_error=lambda m, tb: self._error("Falha no corte", m, tb))

    def ask_repair_before_cut(self, message: str) -> bool:
        r = QMessageBox.question(self, "Corrigir antes de cortar",
                                 message + "\n\nCorrigir a malha automaticamente e cortar?")
        return r == QMessageBox.Yes

    def _finish_cut(self, part_id, res):
        if self._closed:
            return
        self.set_busy(None)
        from ..cutting.plane_cut import CutError
        if isinstance(res, CutError):
            if res.needs_repair and self.ask_repair_before_cut(str(res)):
                self.confirm_cut(repair_first=True)
            elif not res.needs_repair:
                self._error("Não foi possível cortar", str(res))
            return
        repairs, result = res
        if not result.valid:
            failed = "; ".join(f"{c.label}: {c.detail}" for c in result.checks if not c.ok)
            self._error("Corte recusado",
                        "O corte não passou na verificação e o projeto não foi alterado.\n" + failed)
            return
        if repairs:
            ops.apply_repairs(self.doc, [self.doc.state.part(part_id)], repairs)
        a_id, b_id = ops.apply_cut(self.doc, part_id, result)
        self._end_cut_mode()
        self.selected = [a_id]
        self.refresh()
        summary = " · ".join(c.label for c in result.checks)
        self.statusBar().showMessage(f"Corte concluído e verificado: {summary}", 10000)
        if result.notes:
            self.show_cut_notes(result.notes)

    def show_cut_notes(self, notes):
        QMessageBox.information(self, "Corte concluído", "\n\n".join(notes))

    # ============================================================ encaixes
    def start_connectors(self):
        if self._busy or self._conn_joint is not None or self._cut_target is not None:
            return
        joints = self.doc.state.valid_joints()
        if not joints:
            QMessageBox.information(
                self, "Criar encaixes",
                "Os encaixes são criados entre duas peças que saíram de um corte.\n\n"
                "Primeiro corte o modelo (Separar em partes ou Corte por plano) e depois volte aqui.")
            return
        jid = joints[0]["id"]
        for j in joints:  # prefere a junta da peça selecionada
            if any(s in (j["a"], j["b"]) for s in self.selected):
                jid = j["id"]
                break
        self._conn_joint = jid
        self._conn_build = None
        self._conn_cfgs = {}
        self._conn_info = {}
        self._conn_checked = None
        self.tools_dock.hide()
        self.conn_dock.show()
        self.conn_dock.raise_()
        self._update_actions()
        self._analyze_joints(jid)

    def _analyze_joints(self, select):
        """Analisa todas as ligações (contato + sugestões validadas) em segundo plano."""
        state = self.doc.state
        profile = self.conn_panel.current_profile()
        todo = []
        for j in state.valid_joints():
            key, ma, mb = self._joint_key(state, j)
            hit = self._analysis_cache.get(key)
            if hit is not None and hit[0] is ma and hit[1] is mb and hit[2][3] == profile.name:
                self._conn_info[j["id"]] = hit[2][:3]
            else:
                todo.append(j["id"])
        self._fill_joint_list(select)
        if not todo:
            self._joints_analyzed(select, {})
            return
        n = len(todo)
        self.conn_panel.set_busy_text(f"Analisando {n} ligaç{'ão' if n == 1 else 'ões'}…")
        self.set_busy("Analisando as ligações e testando as opções de encaixe…")
        run_task(self._analyze_many, state, todo, profile,
                 on_done=lambda res: self._joints_analyzed(select, res),
                 on_error=lambda m, tb: self._error("Falha na análise", m, tb))

    @staticmethod
    def _joint_key(state, j):
        a, b = state.part(j["a"]), state.part(j["b"])
        ma = a.base_mesh if a.base_mesh is not None else a.mesh
        mb = b.base_mesh if b.base_mesh is not None else b.mesh
        return (j["id"], id(ma), id(mb)), ma, mb

    @staticmethod
    def _analyze_many(state, jids, profile):
        from ..connectors.shapes import JointConfig
        from ..connectors.suggest import base_config
        out = {}
        for jid in jids:
            joint = next(j for j in state.joints if j["id"] == jid)
            pin_on = JointConfig.from_dict(joint["encaixe"]).pin_on if joint.get("encaixe") else "b"
            analysis = ops.analyze_joint(state, jid)
            sug, msg = ops.suggest_connectors(state, jid, analysis, base_config(profile, pin_on=pin_on))
            out[jid] = (analysis, sug, msg, profile.name)
        return out

    def _joints_analyzed(self, select, res):
        if self._closed or self._conn_joint is None:
            return
        self.set_busy(None)
        state = self.doc.state
        for jid, r in res.items():
            j = next(x for x in state.joints if x["id"] == jid)
            key, ma, mb = self._joint_key(state, j)
            if len(self._analysis_cache) > 32:
                self._analysis_cache.clear()
            self._analysis_cache[key] = (ma, mb, r)
            self._conn_info[jid] = r[:3]
        import copy
        from ..connectors.shapes import JointConfig
        for j in state.valid_joints():
            jid = j["id"]
            if jid in self._conn_cfgs:
                continue
            if j.get("encaixe"):
                self._conn_cfgs[jid] = JointConfig.from_dict(j["encaixe"])
            else:
                sug = self._conn_info.get(jid, (None, [], None))[1]
                self._conn_cfgs[jid] = copy.deepcopy(sug[0].config) if sug else None
        if self._conn_checked is None:  # padrão: marca as que têm encaixe possível e ainda não têm
            self._conn_checked = {j["id"] for j in state.valid_joints()
                                  if self._conn_cfgs.get(j["id"]) is not None and not j.get("encaixe")}
        self._fill_joint_list(select)
        self._select_joint(select)

    def _joint(self, jid=None):
        jid = jid or self._conn_joint
        return next((j for j in self.doc.state.valid_joints() if j["id"] == jid), None)

    def _joint_status(self, j) -> str:
        jid = j["id"]
        if self._conn_build is not None and jid in self._conn_build[2]:
            return "✓ aprovada" if self._conn_build[2][jid].valid else "✗ não aprovada"
        if jid in self._conn_info and self._conn_cfgs.get(jid) is None and not j.get("encaixe"):
            return "sem encaixe seguro"
        if j.get("encaixe"):
            return "● com encaixe"
        return ""

    def _fill_joint_list(self, select):
        state = self.doc.state
        if getattr(self, "_conn_checked", None) is None:
            checked = set()
        else:
            checked = self._conn_checked
        items = [(j["id"], ops.joint_label(state, j), self._joint_status(j), j["id"] in checked)
                 for j in state.valid_joints()]
        self.conn_panel.set_joints(items, select)

    def _on_joint_checks(self):
        self._conn_checked = set(self.conn_panel.checked_joints())
        self._invalidate_build()

    def _invalidate_build(self):
        if self._conn_build is not None:
            self._conn_build = None
            self._fill_joint_list(self._conn_joint)
        self.conn_panel.apply_btn.setEnabled(False)

    def _select_joint(self, jid):
        joint = self._joint(jid)
        if joint is None:
            return
        self._conn_joint = jid
        state = self.doc.state
        a, b = state.part(joint["a"]), state.part(joint["b"])
        cfg = self._conn_cfgs.get(jid)
        self.conn_panel.set_part_names(a.name, b.name, cfg.pin_on if cfg else "b")
        self.viewport.set_ghost([] if self.viewport.section_on else [joint["a"], joint["b"]])
        self.viewport.clear_connector_preview()
        if self.viewport.section_on:
            self._apply_section_view()
        info = self._conn_info.get(jid)
        if info is None:
            return
        self._show_analysis(jid, info, cfg)
        if self._conn_build is not None and jid in self._conn_build[2]:
            self.conn_panel.show_checks(self._conn_build[2][jid])
            self.conn_panel.apply_btn.setEnabled(bool(self._conn_build[3]))

    def _show_analysis(self, jid, res, cfg):
        import copy
        analysis, suggestions, message = res
        suggestions = copy.deepcopy(suggestions)
        u = self.display_unit
        main = analysis.main
        if main is None:
            html = f"<span style='color:{theme.WARN}'>Não há superfície de contato entre estas peças.</span>"
        else:
            html = (f"Contato: <b>{analysis.area:.0f} mm²</b>"
                    f"{f' em {len(analysis.regions)} regiões' if len(analysis.regions) > 1 else ''} · "
                    f"forma <b>{main.shape_text}</b><br>"
                    f"Tamanho: <b>{format_length(main.major, u)} × {format_length(main.minor, u)}</b> · "
                    f"maior círculo: <b>Ø {format_length(2 * main.inscribed_radius, u)}</b>")
        self._last_suggestions = suggestions
        self._loading_joint = True
        self.conn_panel.set_analysis(html, suggestions, message, copy.deepcopy(cfg) if cfg else None)
        self._loading_joint = False
        if cfg is not None:
            self._preview_connectors(cfg)

    def _on_conn_config(self, cfg):
        """O usuário mudou o encaixe da ligação selecionada."""
        jid = self._conn_joint
        if jid is None or cfg is None or getattr(self, "_loading_joint", False):
            return
        old = self._conn_cfgs.get(jid)
        if old is None or _cfg_sig(old) != _cfg_sig(cfg):
            self._conn_cfgs[jid] = cfg
            if self._conn_checked is not None and cfg.connectors:
                self._conn_checked.add(jid)
                self.conn_panel.set_checked(jid, True)
            self._invalidate_build()
        self._preview_connectors(cfg)

    def _preview_connectors(self, cfg):
        joint = self._joint()
        if joint is None or cfg is None or not cfg.connectors:
            self.viewport.clear_connector_preview()
            return
        from ..connectors.builder import preview_meshes
        try:
            pins, cavs = preview_meshes(joint, cfg)
        except Exception as exc:  # noqa: BLE001
            log.warning("prévia de encaixe falhou: %s", exc)
            return
        pin_part = joint["a"] if cfg.pin_on == "a" else joint["b"]
        cav_part = joint["b"] if cfg.pin_on == "a" else joint["a"]
        self.viewport.show_connector_preview(pins, cavs, pin_part, cav_part)

    def _conn_items(self):
        checked = self.conn_panel.checked_joints()
        return [(jid, self._conn_cfgs[jid]) for jid in checked
                if self._conn_cfgs.get(jid) is not None and self._conn_cfgs[jid].connectors]

    def build_connectors(self, _cfg=None):
        if self._busy or self._conn_joint is None:
            return
        items = self._conn_items()
        if not items:
            self.conn_panel.checks.setText(
                f"<span style='color:{theme.WARN}'>Marque pelo menos uma ligação que tenha encaixe.</span>")
            return
        import copy
        snapshot = {jid: _cfg_sig(cfg) for jid, cfg in items}
        items = [(jid, copy.deepcopy(cfg)) for jid, cfg in items]
        n = len(items)
        self.set_busy(f"Gerando e validando {n} ligaç{'ão' if n == 1 else 'ões'}…")
        self.conn_panel.checks.setText("Gerando e validando…")
        run_task(ops.build_many, self.doc.state, items,
                 on_done=lambda res: self._build_done(snapshot, res),
                 on_error=lambda m, tb: self._error("Falha ao gerar encaixes", m, tb))

    def _build_done(self, snapshot, res):
        if self._closed or self._conn_joint is None:
            return
        self.set_busy(None)
        final_state, results = res
        ok = [jid for jid in snapshot if results[jid].valid]
        self._conn_build = (snapshot, final_state, results, ok)
        self._fill_joint_list(self._conn_joint)
        bad = [jid for jid in snapshot if not results[jid].valid]
        if self._conn_joint in results:
            self.conn_panel.show_checks(results[self._conn_joint])
        state = self.doc.state
        summary = f"<b style='color:{theme.OK}'>{len(ok)} de {len(snapshot)} ligações aprovadas.</b>"
        if bad:
            names = ", ".join(ops.joint_label(state, next(j for j in state.joints if j["id"] == b)) for b in bad)
            summary += (f"<br><span style='color:{theme.WARN}'>Não aprovadas (ficam sem encaixe se você "
                        f"aplicar agora): {names}. Clique nelas para ver o motivo.</span>")
        if self._conn_joint not in results:
            self.conn_panel.checks.setText(summary)
        else:
            self.conn_panel.checks.setText(summary + "<br><br>" + self.conn_panel.checks.text())
        self.conn_panel.apply_btn.setEnabled(bool(ok))

    def apply_connectors(self, _cfg=None):
        if self._conn_joint is None or self._conn_build is None:
            return
        snapshot, final_state, _results, ok = self._conn_build
        current = {jid: _cfg_sig(cfg) for jid, cfg in self._conn_items()}
        if current != snapshot or not ok:
            self._invalidate_build()
            return
        ops.apply_many(self.doc, final_state, ok)
        self._conn_build = None
        self._conn_checked = (self._conn_checked or set()) - set(ok)
        self.viewport.clear_connector_preview(render=False)
        self.refresh()
        self._fill_joint_list(self._conn_joint)
        self.conn_panel.checks.setText(
            f"<b style='color:{theme.OK}'>Encaixes aplicados em {len(ok)} ligaç{'ão' if len(ok) == 1 else 'ões'}.</b> "
            "Dá para desfazer (Ctrl+Z) ou trocar o tipo aqui mesmo, sem refazer o corte.")
        self.conn_panel.apply_btn.setEnabled(False)
        self.statusBar().showMessage("Encaixes aplicados às peças.", 8000)

    def remove_connectors(self, jid):
        joint = self._joint(jid)
        if joint is None or not joint.get("encaixe"):
            self.statusBar().showMessage("Esta ligação não tem encaixes aplicados.", 5000)
            return
        ops.remove_connectors(self.doc, jid)
        self._conn_build = None
        self.viewport.clear_connector_preview(render=False)
        self.refresh()
        self._fill_joint_list(jid)
        self._select_joint(jid)
        self.statusBar().showMessage("Encaixes removidos; as peças voltaram ao corte original.", 8000)

    def close_connectors(self):
        if self._conn_joint is None:
            return
        self._conn_joint = None
        self._conn_build = None
        self.viewport.clear_connector_preview(render=False)
        self.viewport.set_ghost([])
        if self.viewport.section_on:
            self._apply_section_view()
        self.conn_dock.hide()
        self.tools_dock.show()
        self._update_actions()

    def edit_profiles(self):
        dlg = ProfilesDialog(self)
        if dlg.exec():
            self.conn_panel.reload_profiles()

    # ===================================================== separar em partes
    def start_parts(self, *_, options=None):
        if self._busy or not self.doc.parts or self._seg_target or self._cut_target or self._conn_joint:
            return
        if len(self.selected) == 1:
            part = self.doc.state.part(self.selected[0])
        elif len(self.doc.parts) == 1:
            part = self.doc.parts[0]
        else:
            part = max(self.doc.parts, key=lambda p: p.extents[2])  # o personagem costuma ser o mais alto
        if self.a_section.isChecked():
            self.toggle_section(False)
        if self.a_explode.isChecked():
            self.toggle_explode(False)
        self.selected = [part.id]
        self.parts_panel.select_ids(self.selected)
        colors = getattr(part, "colors", None)
        if options is None:
            options = {"mode": "cores"}
        self._seg_options = dict(options)
        if colors is not None and options.get("mode") == "cores":
            self.set_busy("Separando as partes pelas cores do arquivo…")
        else:
            self.set_busy("Reconhecendo as partes do personagem com a IA (até 1 minuto em modelos grandes)…"
                          if _ai_available() else "Reconhecendo as partes do personagem…")
        run_task(_prepare_segmentation, part.mesh, colors, options,
                 on_done=lambda res: self._parts_ready(part.id, res),
                 on_error=lambda m, tb: self._error("Falha ao reconhecer as partes", m, tb))

    def _parts_ready(self, part_id, res):
        if self._closed:
            return
        self.set_busy(None)
        part = self.doc.state.part(part_id)
        if part is None:
            return
        painter = res
        mesh, seg = painter.mesh, painter.seg
        self._seg_target = part_id
        self._painter = painter
        self._contour_pin = None
        self._contour_last = None
        self.viewport.set_selection([])
        self.tools_dock.hide()
        self.seg_dock.show()
        self.seg_dock.raise_()
        self._update_actions()
        self.viewport.enter_paint_mode(part_id, mesh, self._seg_rgb())
        self.seg_panel.start(part.name, float(np.linalg.norm(mesh.extents)))
        self._seg_refresh_parts(0)
        self.seg_panel.set_notes(seg.notes)
        self.seg_panel.set_has_colors(getattr(part, "colors", None) is not None,
                                      getattr(self, "_seg_options", {}).get("mode", "cores"))
        self._view("front")
        self.statusBar().showMessage("Confira as cores. Botão esquerdo pinta, botão direito gira. "
                                     "Enter separa as peças, Esc cancela.")
        self._ai_working = False
        ready = getattr(painter, "ai", None) is not None
        self.seg_panel.set_ai_ready(ready)
        if ready:
            self.statusBar().showMessage("Partes sugeridas pela IA. Confira; para separar mais (um braço, o "
                                         "cabelo), crie uma cor e use o Clique IA.", 15000)

    def _ai_click(self, face):
        painter = self._painter
        ai = getattr(painter, "ai", None)
        if ai is None:
            self.statusBar().showMessage("A IA ainda está se preparando…", 3000)
            return
        if self._ai_working:
            return
        self._ai_working = True
        self.viewport.setCursor(Qt.BusyCursor)
        self.statusBar().showMessage("A IA está reconhecendo a parte…")

        def done(faces):
            self._ai_working = False
            self.viewport.unsetCursor()
            if self._painter is not painter:
                return
            if len(faces) == 0:
                self.statusBar().showMessage("A IA não reconheceu nada aqui; tente outro ponto ou o pincel.", 6000)
                return
            painter.begin_stroke()
            self._apply_paint(faces, render=True)
            self._seg_refresh_parts()
            self.statusBar().showMessage("Clique de novo no mesmo lugar para pegar uma região maior; "
                                         "Ctrl+Z desfaz.", 8000)

        def fail(m, tb):
            self._ai_working = False
            self.viewport.unsetCursor()
            log.error("clique IA falhou: %s\n%s", m, tb)
            self.statusBar().showMessage("A IA não conseguiu reconhecer esta parte.", 6000)

        cam = self.viewport.plotter.camera
        view_dir = np.asarray(cam.focal_point, float) - np.asarray(cam.position, float)
        run_task(ai.select, int(face), True, view_dir, on_done=done, on_error=fail)

    def _seg_rgb(self):
        seg = self._painter.seg
        table = np.array([[int(c * 255) for c in p.color] for p in seg.parts] + [[90, 90, 90]], dtype=np.uint8)
        return table[np.where(seg.labels >= 0, seg.labels, len(seg.parts))]

    def _seg_refresh_parts(self, select=None):
        seg = self._painter.seg
        self.seg_panel.set_parts(seg.parts, seg.counts(), select)

    def _seg_redraw(self):
        self.viewport.update_paint_colors(self._seg_rgb())

    def _seg_colors(self, faces):
        seg = self._painter.seg
        table = np.array([[int(c * 255) for c in p.color] for p in seg.parts] + [[90, 90, 90]], dtype=np.uint8)
        lab = seg.labels[faces]
        return table[np.where(lab >= 0, lab, len(seg.parts))]

    def _paint_label(self) -> int:
        if self.seg_panel.erase.isChecked():
            return -1
        return max(self.seg_panel.current_part(), 0)

    # ------------------------------------------------------------ ferramenta Contorno
    def _seg_tool_changed(self, tool, radius):
        self.viewport.set_paint_tool(tool, radius)
        if tool != "contorno":
            self._contour_reset()
            return
        self._contour_last = None
        self.viewport.show_contour("hover", None)
        self._contour_step_msg()
        painter = self._painter
        if painter is not None and not getattr(painter, "_arrays_ready", False):
            # prepara os dados do contorno em segundo plano, antes do primeiro uso
            run_task(painter._arrays, on_done=lambda *_: None, on_error=lambda *_: None)

    def _contour_reset(self):
        self._contour_pin = None
        self._contour_last = None
        self._contour_next = None
        self._contour_timer.stop()
        self.viewport.show_contour("pin", None)
        self.viewport.show_contour("hover", None)
        self._contour_step_msg()

    def _contour_step_msg(self):
        tip = self.seg_panel.contour_tip.isChecked()
        if self._contour_pin is None:
            self.seg_panel.set_contour_msg("Passo 1: leve o mouse até o primeiro limite (linha amarela) e clique.")
        elif tip:
            self.seg_panel.set_contour_msg("Passo 2: clique do lado que você quer pintar. Esc recomeça.")
        else:
            self.seg_panel.set_contour_msg("Passo 2: clique no outro limite. A região entre as duas linhas será "
                                           "pintada. Esc recomeça.")

    def _contour_axis(self):
        """Normal do plano do corte conforme a escolha do painel: (eixo, fixo).

        Horizontal = linha no nível do chão (plano perpendicular a Z); Vertical = linha em pé, de
        frente para a câmera. A inclinação gira a linha na tela, em torno da direção da visão."""
        mode = self.seg_panel.contour_dir.currentData()
        if mode == "auto":
            return None, False
        cam = self.viewport.plotter.camera
        view = np.asarray(cam.focal_point, float) - np.asarray(cam.position, float)
        view /= max(np.linalg.norm(view), 1e-12)
        up = np.array([0.0, 0.0, 1.0])
        if mode == "vertical":
            right = np.cross(view, up)
            if np.linalg.norm(right) < 1e-6:  # olhando de cima: usa o "para cima" da tela
                right = np.cross(view, np.asarray(cam.up, float))
            n = right / max(np.linalg.norm(right), 1e-12)
        else:
            n = up
        a = np.radians(self.seg_panel.contour_tilt.value())
        if a:
            k = view  # Rodrigues: gira n em torno da direção da visão
            n = n * np.cos(a) + np.cross(k, n) * np.sin(a) + k * (k @ n) * (1 - np.cos(a))
        return n / max(np.linalg.norm(n), 1e-12), True

    def _contour_dir_changed(self):
        self._contour_last = None
        if self._contour_req is not None and self.seg_panel.tool() == "contorno":
            face, point = self._contour_req
            self._contour_hover(face, point)

    def _contour_tilt_step(self, step):
        if self._painter is None or self.seg_panel.tool() != "contorno":
            return
        sl = self.seg_panel.contour_tilt
        sl.setValue(max(sl.minimum(), min(sl.maximum(), sl.value() + step)))

    def _contour_points(self, ring):
        """Segmentos da linha reta, levemente afastados da superfície para aparecerem por cima."""
        p = self._painter
        p._arrays()
        segs = ring.segments.copy()
        segs += p.normals[ring.seg_faces][:, None, :] * (0.002 * p._diag)
        return segs

    def _contour_hover(self, face, point):
        """Mouse sobre o modelo: o contorno é calculado quando o mouse para um instante,
        em segundo plano, e só o pedido mais recente vale (os antigos são descartados)."""
        if self._painter is None or self.seg_panel.tool() != "contorno" or self._contour_working:
            return
        r = self.seg_panel.radius_mm()
        point = np.asarray(point, float)
        self._contour_req = (int(face), point)
        last = self._contour_last
        if last is not None and np.linalg.norm(last[0] - point) < 0.25 * r:
            return
        self._contour_next = (int(face), point, r)
        if not self._contour_timer.isActive():
            self._contour_timer.start()  # no máximo um cálculo a cada ~0,1 s, sempre o mais recente

    def _contour_run(self):
        if self._contour_busy:
            return  # termina o atual; o pedido mais novo roda em seguida
        req, self._contour_next = self._contour_next, None
        if req is None or self._painter is None or self._contour_working:
            return
        face, point, r = req
        painter = self._painter
        painter._arrays()
        last = self._contour_last
        axis, fixed = self._contour_axis()
        # automática, perto do contorno anterior: reaproveita a direção (muito mais rápido)
        if not fixed and last is not None and last[1] is not None and \
                np.linalg.norm(last[0] - point) < 0.15 * painter._diag:
            axis = last[1].axis
        self._contour_busy = True

        def done(c):
            self._contour_busy = False
            if self._closed or self._painter is not painter:
                return
            self._contour_last = (point, c, r)
            if self.seg_panel.tool() == "contorno" and not self._contour_working:
                if c is None:
                    self.viewport.show_contour("hover", None)
                    self.seg_panel.set_contour_msg(
                        "Aqui a linha não dá a volta na peça. Mova o mouse, incline a linha ([ e ]) ou troque "
                        "a direção.", warn=True)
                else:
                    self.viewport.show_contour("hover", self._contour_points(c))
                    self._contour_step_msg()
            if self._contour_next is not None:
                self._contour_run()

        def fail(*_):
            self._contour_busy = False
            if self._contour_next is not None:
                self._contour_run()

        run_task(painter.plane_ring, face, point, r, axis, fixed, on_done=done, on_error=fail)

    def _contour_click(self, face, point):
        """Clique com a ferramenta Contorno. Nada pesado roda na tela: se o contorno sob o mouse
        já está pronto, ele é usado na hora; senão é calculado em segundo plano."""
        if self._contour_working:
            self.statusBar().showMessage("Calculando o contorno…", 2000)
            return
        painter = self._painter
        painter._arrays()
        r = self.seg_panel.radius_mm()
        point = np.asarray(point, float)
        tip = self.seg_panel.contour_tip.isChecked()
        pin = self._contour_pin
        last = self._contour_last
        ready = None
        if last is not None and last[1] is not None and np.linalg.norm(last[0] - point) < max(2 * r, 0.02 * painter._diag):
            ready = last[1]
        need_contour = not (pin is not None and tip)
        axis, fixed = self._contour_axis()
        if not fixed and last is not None and last[1] is not None:
            axis = last[1].axis
        self._contour_working = True
        self._contour_timer.stop()
        self.viewport.setCursor(Qt.BusyCursor)

        def work():
            c = ready
            if need_contour and c is None:
                c = painter.plane_ring(int(face), point, r, axis, fixed)
            if pin is None:
                return c, None, "", []
            if tip:
                faces, msg, planes = painter.fill_planes(pin, None, int(face))
            elif c is None:
                faces, msg, planes = np.zeros(0, np.int64), ("Aqui não achei um corte que dê a volta só nesta "
                                                             "parte; clique noutro ponto do segundo limite."), []
            else:
                faces, msg, planes = painter.fill_planes(pin, c)
            return c, faces, msg, planes

        def done(res):
            self._contour_working = False
            self.viewport.unsetCursor()
            if self._closed or self._painter is not painter:
                return
            c, faces, msg, planes = res
            if pin is None:
                if c is None:
                    self._contour_warn("Aqui a linha não dá a volta na peça. Clique noutro ponto, incline a "
                                       "linha ([ e ]) ou troque a direção.")
                    return
                self._contour_pin = c
                self._contour_last = (point, c, r)
                self.viewport.show_contour("pin", self._contour_points(c))
                self._contour_step_msg()
                self.statusBar().showMessage("Primeiro limite marcado (linha azul).", 6000)
                return
            if faces is None or not len(faces):
                self._contour_warn(msg + " O primeiro limite (azul) continua marcado; Esc recomeça.")
                return
            painter.begin_stroke()
            label = self._paint_label()
            self._apply_paint(faces, render=True)
            if label >= 0:
                # a separação vai cortar exatamente nesses planos (corte reto e simétrico)
                from ..segmentation.slab import Slab
                for origin, normal, other in planes:
                    if other >= 0 and other != label:
                        painter.seg.hints.append(Slab(np.asarray(origin), np.asarray(normal), None, label, other))
            self._seg_refresh_parts()
            self._contour_pin = None
            self.viewport.show_contour("pin", None)
            self.seg_panel.set_contour_msg(f"Pronto: região pintada ({len(faces)} triângulos). Ctrl+Z desfaz. "
                                           "Clique de novo para marcar outra.")
            self.statusBar().showMessage(f"Região pintada ({len(faces)} triângulos). Ctrl+Z desfaz.", 6000)

        def fail(m, tb):
            self._contour_working = False
            self.viewport.unsetCursor()
            log.error("contorno falhou: %s\n%s", m, tb)
            self._contour_warn("Não foi possível calcular o contorno aqui.")

        run_task(work, on_done=done, on_error=fail)

    def _contour_warn(self, text):
        self.seg_panel.set_contour_msg(text, warn=True)
        self.statusBar().showMessage(text, 10000)
        QApplication.beep()

    def _paint_press(self, face, point):
        if self._painter is None:
            return
        if self.seg_panel.tool() == "contorno":
            self._contour_click(face, point)
            return
        if self.seg_panel.tool() == "ia":
            self._ai_click(face)
            return
        self._painter.begin_stroke()
        self._last_paint_pt = None
        tool = self.seg_panel.tool()
        if tool == "balde":
            faces = self._painter.bucket_faces(face, self.seg_panel.max_angle())
            self._apply_paint(faces, render=True)
            self._paint_release()
            return
        self._paint_drag(face, point, render=True)

    def _paint_drag(self, face, point, render=False):
        if self._painter is None:
            return
        tool = self.seg_panel.tool()
        if tool not in ("pincel", "inteligente"):
            return
        angle = self.seg_panel.max_angle() if tool == "inteligente" else None
        r = self.seg_panel.radius_mm()
        point = np.asarray(point, float)
        # movimento rápido: preenche o caminho entre o ponto anterior e o atual
        pts = [point]
        last = getattr(self, "_last_paint_pt", None)
        if last is not None:
            dist = float(np.linalg.norm(point - last))
            steps = int(dist / max(r * 0.5, 1e-6))
            if 0 < steps <= 200:
                pts += [last + (point - last) * t for t in np.linspace(0, 1, steps + 1)[1:-1]]
        self._last_paint_pt = point
        _, near = self._painter.tree.query(np.asarray(pts))
        seeds = np.r_[int(face), np.asarray(near, np.int64)[1:]]
        faces = self._painter.brush_path(seeds, pts, r, angle)
        self._apply_paint(faces, render=render)

    def _apply_paint(self, faces, render=False):
        changed = self._painter.paint(faces, self._paint_label())
        if len(changed):
            self.viewport.set_face_colors(changed, self._seg_colors(changed), render=render)

    def _paint_release(self):
        self._last_paint_pt = None
        if self._painter is not None:
            self._seg_refresh_parts()

    def _paint_polygon(self, points):
        if self._painter is None:
            return
        pos, par = self.viewport.camera_info()
        faces = self._painter.polygon_faces(points, self.viewport.world_to_display, pos, par)
        self._painter.begin_stroke()
        self._apply_paint(faces, render=True)
        self._seg_refresh_parts()

    def _seg_history(self, undo: bool):
        if self._painter is None:
            return
        ok = self._painter.undo() if undo else self._painter.redo()
        if ok:
            self._seg_redraw()
            self._seg_refresh_parts()

    def _seg_add_part(self):
        seg = self._painter.seg
        idx = seg.add_part()
        self._seg_refresh_parts(idx)
        self.seg_panel.erase.setChecked(False)
        if self.seg_panel.tool() == "girar":
            self.seg_panel.set_tool("pincel")
        self.statusBar().showMessage(f"Nova cor “{seg.parts[idx].name}”: pinte a área que vai virar essa peça. "
                                     "Duplo clique no nome para renomear.", 8000)

    def _seg_remove_part(self, index):
        seg = self._painter.seg
        if len(seg.parts) <= 1:
            return
        self._painter.begin_stroke()
        seg.remove_part(index, self._painter.csr)
        self._painter.undo_stack.clear()  # a lista de cores mudou: desfazer antigo não vale mais
        self._seg_redraw()
        self._seg_refresh_parts(max(index - 1, 0))

    def _seg_rename_part(self, index, name):
        self._painter.seg.parts[index].name = name

    def _seg_recolor_part(self, index, rgb):
        self._painter.seg.parts[index].color = tuple(rgb)
        self._seg_redraw()
        self._seg_refresh_parts(index)

    def _seg_resuggest(self):
        if self._seg_target is None or self._busy:
            return
        part = self.doc.state.part(self._seg_target)
        options = self.seg_panel.color_options() if getattr(part, "colors", None) is not None else None
        self._end_parts_mode()
        self.selected = [part.id]
        self.start_parts(options=options)

    def _end_parts_mode(self):
        self._seg_target = None
        self._painter = None
        self._contour_pin = None
        self._contour_last = None
        self.viewport.exit_paint_mode()
        self.seg_dock.hide()
        self.tools_dock.show()
        self.statusBar().clearMessage()
        self._update_actions()

    def cancel_parts(self):
        if self._seg_target is not None:
            self._end_parts_mode()
            self.viewport.set_selection(self.selected)

    def confirm_parts(self):
        if self._seg_target is None or self._busy or self._painter is None:
            return
        part_id = self._seg_target
        mesh, seg = self._painter.mesh, self._painter.seg.copy()
        self.set_busy("Separando as peças…")
        run_task(_safe_split, mesh, seg,
                 on_done=lambda res: self._finish_parts(part_id, res),
                 on_error=lambda m, tb: self._error("Falha ao separar", m, tb))

    def ask_split_notes(self, notes) -> bool:
        r = QMessageBox.question(self, "Separar em partes",
                                 "\n\n".join(notes) + "\n\nSeparar assim mesmo? (Não = voltar e ajustar a pintura)")
        return r == QMessageBox.Yes

    def _finish_parts(self, part_id, result):
        if self._closed:
            return
        self.set_busy(None)
        from ..cutting.plane_cut import CutError
        if isinstance(result, CutError):
            self._error("Não foi possível separar", str(result))
            return
        if not result.valid:
            failed = "; ".join(f"{c.label}: {c.detail}" for c in result.checks if not c.ok)
            self._error("Separação recusada", "O projeto não foi alterado.\n" + failed)
            return
        if result.notes and not self.ask_split_notes(result.notes):
            self.seg_panel.set_notes(result.notes)
            return
        ids = ops.apply_split(self.doc, part_id, result)
        then = self.seg_panel.then_connectors.isChecked()
        self._end_parts_mode()
        self.selected = []
        self.refresh()
        self.statusBar().showMessage(f"{len(ids)} peças separadas e verificadas.", 10000)
        if then and self.doc.state.valid_joints():
            self.start_connectors()

    # ===================================================== vistas de montagem
    def toggle_explode(self, on=None):
        on = self.a_explode.isChecked() if on is None or not isinstance(on, bool) else on
        self.a_explode.setChecked(on)
        self.viewport.set_explode(0.6 if on else 0.0)

    def toggle_section(self, on=None):
        on = self.a_section.isChecked() if on is None or not isinstance(on, bool) else on
        self.a_section.setChecked(on)
        if on:
            self._apply_section_view()
        else:
            self.viewport.set_section(False)
            joint = self._joint() if self._conn_joint else None
            if joint is not None:
                self.viewport.set_ghost([joint["a"], joint["b"]])

    def _view(self, name):
        self.viewport.view(name)
        if self.viewport.section_on:  # o corte de visualização acompanha o ângulo da câmera
            self._apply_section_view()

    def _apply_section_view(self):
        """Corta o desenho de frente para a câmera; na tela de encaixes passa pelo centro da junta."""
        d = np.asarray(self.viewport.plotter.camera.direction, float)
        joint = self._joint() if self._conn_joint else None
        if joint is None:
            self.viewport.set_ghost([])
            self.viewport.set_section(True, None, d)
            return
        n = np.asarray(joint["plano"]["normal"], float)
        n /= np.linalg.norm(n) or 1.0
        sec = d - n * (d @ n)  # contém o eixo do encaixe: mostra pino e cavidade de lado
        if np.linalg.norm(sec) < 0.2:
            axis = np.eye(3)[int(np.argmin(np.abs(n)))]
            sec = axis - n * (axis @ n)
        self.viewport.set_ghost([])  # transparência + corte confunde; mostra sólido
        self.viewport.set_section(True, joint["plano"]["origem"], sec)

    # ======================================================= base / totem
    def start_base(self):
        if (self._busy or self._cut_target is not None or self._base_mode
                or self._conn_joint is not None or self._seg_target is not None):
            return
        from ..bases.base_builder import BaseSpec, TextSpec, spec_for_part
        part = self.doc.state.part(self.selected[0]) if len(self.selected) == 1 else None
        self._base_edit_id = None
        if part is None and len(self.doc.parts) == 1 and not ops.is_base_part(self.doc.parts[0]):
            part = self.doc.parts[0]
        if ops.is_base_part(part):
            spec = ops.base_spec_of(part)
            self._base_edit_id = part.id
            title = f"Editar “{part.name}”"
        elif part is not None:
            spec = spec_for_part(part.bounds, target_id=part.id)
            title = f"Base para “{part.name}”"
        elif self.doc.parts:
            spec = spec_for_part(self.doc.state.bounds())
            title = "Base para o modelo"
        else:
            spec = BaseSpec(texts=[TextSpec()])
            title = "Nova base"
        self._base_mode = True
        self._base_reframe = True
        self.tools_dock.hide()
        self.base_dock.show()
        self.base_dock.raise_()
        self.viewport.set_selection([])
        target = ops.base_target(self.doc, spec)
        anchor = None
        if target is not None:
            src = target.fit_source if target.fit_source is not None else target.mesh
            lo, hi = src.bounds
            anchor = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)
        self.viewport.begin_preview(hide_id=self._base_edit_id,
                                    ghost_id=target.id if target is not None else None)
        self._update_actions()
        self.statusBar().showMessage("Ajuste a base e clique em Criar. Esc cancela.")
        self.base_panel.start(spec, title, editing=self._base_edit_id is not None, anchor=anchor)

    def _on_base_spec(self, spec):
        if not self._base_mode:
            return
        self._base_gen += 1
        gen = self._base_gen
        self.base_panel.set_info("Gerando prévia…", ok=False)
        run_task(_safe_base, spec, ops.base_target(self.doc, spec), on_done=lambda res: self._base_preview_done(gen, res),
                 on_error=lambda m, tb: self._base_preview_done(gen, RuntimeError(m)))

    def _base_preview_done(self, gen, res):
        if self._closed or not self._base_mode or gen != self._base_gen:
            return
        if isinstance(res, Exception):
            self.viewport.show_preview(None)
            self.base_panel.set_info(f"<span style='color:{theme.ERR}'>{res}</span>", ok=False)
            return
        self.viewport.show_preview(res.mesh, reset_camera=self._base_reframe)
        self._base_reframe = False
        if res.spec.seat:
            self.base_panel.set_seat_height(res.spec.center[2])
        u = self.display_unit
        vol = f"{res.volume / 1000:.1f}".replace(".", ",")
        html = f"Tamanho: <b>{format_dims(res.mesh.extents, u)}</b><br>Volume: <b>{vol} cm³</b>"
        if res.fit_notes:
            html += "<br>" + "<br>".join(res.fit_notes)
        if res.warnings:
            items = "".join(f"<li>{w}</li>" for w in res.warnings)
            html += f"<ul style='color:{theme.WARN}; margin-left:-20px'>{items}</ul>"
        else:
            html += f"<br><span style='color:{theme.OK}'>Pronta para imprimir.</span>"
        self.base_panel.set_info(html, ok=True)

    def _end_base_mode(self):
        self._base_mode = False
        self._base_gen += 1  # descarta prévias pendentes
        self.viewport.end_preview()
        self.base_dock.hide()
        self.tools_dock.show()
        self.statusBar().clearMessage()
        self._update_actions()

    def cancel_base(self):
        if self._base_mode:
            self._end_base_mode()
            self.viewport.set_selection(self.selected)

    def confirm_base(self):
        if not self._base_mode or self._busy:
            return
        spec = self.base_panel.spec()
        self.set_busy("Gerando a base…")
        run_task(_safe_base, spec, ops.base_target(self.doc, spec), on_done=self._finish_base,
                 on_error=lambda m, tb: self._error("Falha ao gerar a base", m, tb))

    def _finish_base(self, res):
        if self._closed:
            return
        self.set_busy(None)
        if isinstance(res, Exception):
            self._error("Não foi possível criar a base", str(res))
            return
        edit_id = self._base_edit_id
        pid = ops.apply_base(self.doc, res, replace_id=edit_id)
        self._end_base_mode()
        self.selected = [pid]
        self.refresh()
        name = self.doc.state.part(pid).name
        self.statusBar().showMessage(f"{'Atualizada' if edit_id else 'Criada'}: {name}. "
                                     "Selecione-a e clique em Base / Totem para editar.", 10000)

    # ============================================================== seleção
    def _on_viewport_click(self, pid):
        mods = QApplication.keyboardModifiers()
        if pid is None:
            if not (mods & (Qt.ControlModifier | Qt.ShiftModifier)):
                self.selected = []
        elif mods & (Qt.ControlModifier | Qt.ShiftModifier):
            self.selected = [s for s in self.selected if s != pid] if pid in self.selected else self.selected + [pid]
        else:
            self.selected = [pid]
        self.parts_panel.select_ids(self.selected)
        self.viewport.set_selection(self.selected)
        self._update_actions()
        self._show_reports()

    def _on_list_selection(self, ids):
        self.selected = ids
        self.viewport.set_selection(ids)
        self._update_actions()
        self._show_reports()

    def _on_visibility(self, pid, visible):
        part = self.doc.state.part(pid)
        if part and part.visible != visible:
            ops.set_visible(self.doc, pid, visible)
            QTimer.singleShot(0, self.refresh)

    def _on_rename(self, pid, name):
        part = self.doc.state.part(pid)
        if part and name.strip() and part.name != name.strip():
            ops.rename_part(self.doc, pid, name)
            QTimer.singleShot(0, self.refresh)

    def _on_unit_changed(self, idx):
        self.display_unit = Unit.parse(self.unit_combo.itemData(idx))
        self.settings.setValue("display_unit", self.display_unit.value)
        self.doc.display_unit = self.display_unit
        if hasattr(self, "parts_panel"):
            self.parts_panel.set_parts(self.doc.parts, self.selected, self.display_unit)
            self._update_status_static()
            self._show_reports()

    # ======================================================= arrastar/soltar
    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].toLocalFile().lower().endswith(MODEL_EXTS + (PROJECT_EXT,)):
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        path = urls[0].toLocalFile() if urls else ""
        if not path or not os.path.isfile(path):
            return
        if path.lower().endswith(PROJECT_EXT) or not self.doc.parts:
            self.open_path(path)
        else:
            self.open_model(path, new_project=False)

    def closeEvent(self, event):
        if self.confirm_discard():
            self._closed = True
            self._cut_timer.stop()
            self._base_gen += 1
            self.conn_panel._timer.stop()
            self.viewport.exit_paint_mode(render=False)
            self._analysis_cache.clear()
            from ..connectors.builder import clear_cache
            clear_cache()
            if self._busy:
                QApplication.restoreOverrideCursor()
            self.viewport.close()
            event.accept()
        else:
            event.ignore()
