"""Painel de encaixes (Etapa 3): analisar, sugerir, ajustar, gerar/validar e aplicar."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from ..connectors.shapes import KINDS, Connector, JointConfig
from ..connectors.tolerance import FIT_PRESS, FIT_SLIDE, load_profiles
from . import theme

COLUMNS = [("diameter", "Ø / Larg."), ("length", "Comp."), ("height", "Altura"), ("u", "X"), ("v", "Y"),
           ("rotation", "Giro°")]


class ConnectorPanel(QWidget):
    joint_selected = Signal(str)
    config_changed = Signal(object)  # JointConfig
    build_requested = Signal(object)
    apply_requested = Signal(object)
    remove_requested = Signal(str)
    profiles_requested = Signal()
    selection_changed = Signal()  # marcou/desmarcou ligações
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._cfg: JointConfig | None = None
        self._loading = False
        self._suggestions = []
        self._names = ("a", "b")
        self.profiles = load_profiles()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("Panel")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 8, 10, 10)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        title = QLabel("Encaixes")
        title.setObjectName("Headline")
        lay.addWidget(title)
        hint = QLabel("Marque as ligações que devem receber encaixe e clique numa delas para ver ou trocar "
                      "o encaixe. Depois: Gerar e validar → Aplicar (todas as marcadas de uma vez). "
                      "Nada muda no projeto antes de Aplicar.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        lay.addWidget(self._section("Ligações (peças cortadas)"))
        self.joints = QListWidget()
        self.joints.setMaximumHeight(170)
        self.joints.setToolTip("Marque as ligações que devem receber encaixe. Clique para ver os detalhes. "
                               "Também dá para clicar numa peça no 3D.")
        self.joints.currentRowChanged.connect(self._joint_changed)
        self.joints.itemChanged.connect(self._joint_checked)
        lay.addWidget(self.joints)
        jrow = QHBoxLayout()
        all_btn = QPushButton("Marcar todas")
        all_btn.clicked.connect(lambda: self._check_all(True))
        none_btn = QPushButton("Desmarcar todas")
        none_btn.clicked.connect(lambda: self._check_all(False))
        jrow.addWidget(all_btn)
        jrow.addWidget(none_btn)
        lay.addLayout(jrow)
        lay.addWidget(self._section("Ligação selecionada"))

        self.analysis = QLabel("—")
        self.analysis.setWordWrap(True)
        self.analysis.setTextFormat(Qt.RichText)
        lay.addWidget(self.analysis)

        lay.addWidget(self._section("Sugestões"))
        self.suggestions = QListWidget()
        self.suggestions.setMaximumHeight(130)
        self.suggestions.currentRowChanged.connect(self._suggestion_chosen)
        lay.addWidget(self.suggestions)
        self.reason = QLabel()
        self.reason.setObjectName("Hint")
        self.reason.setWordWrap(True)
        lay.addWidget(self.reason)

        box = QGroupBox("Ajustes")
        form = QFormLayout(box)
        self.kind = QComboBox()
        for k, label in KINDS.items():
            self.kind.addItem(label, k)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        form.addRow("Tipo:", self.kind)
        self.pin_on = QComboBox()
        self.pin_on.currentIndexChanged.connect(self._edited)
        form.addRow("Pino em:", self.pin_on)
        prof_row = QHBoxLayout()
        self.profile = QComboBox()
        self._fill_profiles()
        self.profile.currentIndexChanged.connect(self._profile_changed)
        self.fit = QComboBox()
        self.fit.addItem("Deslizante", FIT_SLIDE)
        self.fit.addItem("Pressão", FIT_PRESS)
        self.fit.setToolTip("Deslizante: monta e desmonta. Pressão: fica preso (não use em paredes finas ou TPU).")
        self.fit.currentIndexChanged.connect(self._profile_changed)
        btn_prof = QPushButton("Perfis…")
        btn_prof.clicked.connect(self.profiles_requested)
        prof_row.addWidget(self.profile, 1)
        prof_row.addWidget(self.fit)
        prof_row.addWidget(btn_prof)
        form.addRow("Material:", self._wrap(prof_row))
        self.clearance = self._spin(0.0, 1.0, 0.01, " mm", 2)
        self.clearance.setToolTip("Folga por lado aplicada à cavidade")
        self.depth_clearance = self._spin(0.0, 2.0, 0.05, " mm", 2)
        self.min_wall = self._spin(0.4, 5.0, 0.1, " mm", 1)
        self.min_wall.setToolTip("Espessura mínima que deve sobrar em volta da cavidade")
        form.addRow("Folga por lado:", self.clearance)
        form.addRow("Folga no fundo:", self.depth_clearance)
        form.addRow("Parede mínima:", self.min_wall)
        lay.addWidget(box)

        lay.addWidget(self._section("Posição e tamanho de cada encaixe (mm)"))
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([c[1] for c in COLUMNS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setMaximumHeight(120)
        self.table.itemChanged.connect(self._edited)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        add = QPushButton("+ Encaixe")
        add.clicked.connect(self._add_row)
        rem = QPushButton("− Remover")
        rem.clicked.connect(self._remove_row)
        row.addWidget(add)
        row.addWidget(rem)
        lay.addLayout(row)

        lay.addWidget(self._section("Validação"))
        self.checks = QLabel("Clique em “Gerar e validar”.")
        self.checks.setWordWrap(True)
        self.checks.setTextFormat(Qt.RichText)
        lay.addWidget(self.checks)

        b1 = QHBoxLayout()
        self.build_btn = QPushButton(theme.icon("analyze"), "Gerar e validar")
        self.build_btn.setToolTip("Gera e valida os encaixes de todas as ligações marcadas")
        self.build_btn.clicked.connect(lambda: self.build_requested.emit(None))
        self.apply_btn = QPushButton(theme.icon("connector"), "Aplicar")
        self.apply_btn.setToolTip("Aplica de uma vez os encaixes aprovados de todas as ligações marcadas")
        self.apply_btn.setObjectName("Primary")
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(lambda: self.apply_requested.emit(None))
        b1.addWidget(self.build_btn)
        b1.addWidget(self.apply_btn, 1)
        lay.addLayout(b1)
        b2 = QHBoxLayout()
        self.remove_btn = QPushButton("Remover encaixes")
        self.remove_btn.setToolTip("Remove os encaixes já aplicados da ligação selecionada")
        self.remove_btn.clicked.connect(lambda: self.remove_requested.emit(self.current_joint() or ""))
        close = QPushButton("Fechar")
        close.setShortcut("Esc")
        close.clicked.connect(self.closed)
        b2.addWidget(self.remove_btn)
        b2.addWidget(close)
        lay.addLayout(b2)
        lay.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(lambda: self._cfg and self.config_changed.emit(self.config()))

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _section(text):
        lab = QLabel(text.upper())
        lab.setObjectName("SectionTitle")
        return lab

    @staticmethod
    def _wrap(layout):
        w = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    def _spin(self, lo, hi, step, suffix, dec):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(dec)
        s.setSuffix(suffix)
        s.setKeyboardTracking(False)
        s.valueChanged.connect(self._edited)
        return s

    def _fill_profiles(self, select: str | None = None):
        self.profile.blockSignals(True)
        self.profile.clear()
        for p in self.profiles:
            self.profile.addItem(p.name, p.name)
        if select:
            i = self.profile.findData(select)
            if i >= 0:
                self.profile.setCurrentIndex(i)
        self.profile.blockSignals(False)

    def reload_profiles(self):
        self.profiles = load_profiles()
        self._fill_profiles(self.profile.currentData())

    def current_profile(self):
        name = self.profile.currentData()
        return next((p for p in self.profiles if p.name == name), self.profiles[0])

    # -------------------------------------------------------------- dados
    def set_joints(self, items, select: str | None = None):
        """items: (id, rótulo, situação, marcada)."""
        self._joint_ids = [it[0] for it in items]
        self.joints.blockSignals(True)
        cur = select or self.current_joint()
        self.joints.clear()
        for jid, label, status, checked in items:
            it = QListWidgetItem(label + (f"  ·  {status}" if status else ""))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            it.setData(Qt.UserRole, jid)
            self.joints.addItem(it)
        if cur in self._joint_ids:
            self.joints.setCurrentRow(self._joint_ids.index(cur))
        self.joints.blockSignals(False)

    def current_joint(self):
        it = self.joints.currentItem()
        return it.data(Qt.UserRole) if it else None

    def select_joint(self, jid):
        if jid in getattr(self, "_joint_ids", []):
            self.joints.setCurrentRow(self._joint_ids.index(jid))

    def checked_joints(self) -> list[str]:
        return [self.joints.item(i).data(Qt.UserRole) for i in range(self.joints.count())
                if self.joints.item(i).checkState() == Qt.Checked]

    def set_checked(self, jid, on: bool):
        for i in range(self.joints.count()):
            it = self.joints.item(i)
            if it.data(Qt.UserRole) == jid:
                self.joints.blockSignals(True)
                it.setCheckState(Qt.Checked if on else Qt.Unchecked)
                self.joints.blockSignals(False)

    def _check_all(self, on: bool):
        self.joints.blockSignals(True)
        for i in range(self.joints.count()):
            self.joints.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.joints.blockSignals(False)
        self.selection_changed.emit()

    def _joint_checked(self, _item):
        self.selection_changed.emit()

    def set_part_names(self, name_a: str, name_b: str, pin_on: str = "b"):
        self._names = (name_a, name_b)
        self.pin_on.blockSignals(True)
        self.pin_on.clear()
        self.pin_on.addItem(f"{name_b} (cavidade em {name_a})", "b")
        self.pin_on.addItem(f"{name_a} (cavidade em {name_b})", "a")
        self.pin_on.setCurrentIndex(0 if pin_on == "b" else 1)
        self.pin_on.blockSignals(False)

    def set_busy_text(self, text: str):
        self.analysis.setText(f"<span style='color:{theme.TEXT_DIM}'>{text}</span>")

    def set_analysis(self, html: str, suggestions, message: str | None, current: JointConfig | None):
        self.analysis.setText(html)
        self._suggestions = suggestions
        self.suggestions.blockSignals(True)
        self.suggestions.clear()
        for s in suggestions:
            it = QListWidgetItem(("★ " if s.recommended else "   ") + s.title)
            it.setToolTip(s.reason)
            self.suggestions.addItem(it)
        self.suggestions.blockSignals(False)
        if message:
            self.reason.setText(f"<span style='color:{theme.WARN}'>⚠ {message}</span>")
        if current is not None:
            self.load_config(current)
            self.reason.setText("Encaixe atual desta junta. Escolha uma sugestão para trocar.")
        elif suggestions:
            self.suggestions.setCurrentRow(0)
        else:
            self._cfg = None
            self.table.setRowCount(0)
            self.build_btn.setEnabled(False)

    def _suggestion_chosen(self, row: int):
        if 0 <= row < len(self._suggestions):
            s = self._suggestions[row]
            self.reason.setText(s.reason)
            self.load_config(copy.deepcopy(s.config))

    def load_config(self, cfg: JointConfig):
        self._loading = True
        try:
            self._cfg = cfg
            self.build_btn.setEnabled(True)
            if cfg.connectors:
                i = self.kind.findData(cfg.connectors[0].kind)
                self.kind.setCurrentIndex(max(i, 0))
            self.pin_on.setCurrentIndex(0 if cfg.pin_on == "b" else 1)
            i = self.profile.findData(cfg.profile)
            if i >= 0:
                self.profile.setCurrentIndex(i)
            self.fit.setCurrentIndex(0 if cfg.fit == FIT_SLIDE else 1)
            self.clearance.setValue(cfg.clearance)
            self.depth_clearance.setValue(cfg.depth_clearance)
            self.min_wall.setValue(cfg.min_wall)
            self._fill_table(cfg.connectors)
        finally:
            self._loading = False
        self._invalidate()

    def _fill_table(self, conns):
        self.table.blockSignals(True)
        self.table.setRowCount(len(conns))
        for r, c in enumerate(conns):
            for col, (key, _) in enumerate(COLUMNS):
                val = c.width if (key == "diameter" and c.kind == "retangular") else getattr(c, key)
                if key == "length" and c.kind != "retangular":
                    item = QTableWidgetItem("—")
                    item.setFlags(Qt.ItemIsEnabled)
                else:
                    item = QTableWidgetItem(f"{val:.2f}")
                self.table.setItem(r, col, item)
        self.table.blockSignals(False)

    def config(self) -> JointConfig:
        cfg = copy.deepcopy(self._cfg) if self._cfg else JointConfig()
        cfg.pin_on = self.pin_on.currentData() or "b"
        cfg.profile = self.profile.currentData() or "PLA"
        cfg.fit = self.fit.currentData()
        cfg.clearance = self.clearance.value()
        cfg.depth_clearance = self.depth_clearance.value()
        cfg.min_wall = self.min_wall.value()
        kind = self.kind.currentData()
        conns = []
        for r in range(self.table.rowCount()):
            base = cfg.connectors[r] if r < len(cfg.connectors) else Connector()
            c = copy.deepcopy(base)
            c.kind = kind
            for col, (key, _) in enumerate(COLUMNS):
                item = self.table.item(r, col)
                try:
                    val = float(item.text().replace(",", ".")) if item else None
                except ValueError:
                    val = None
                if val is None:
                    continue
                if key == "diameter":
                    if kind == "retangular":
                        c.width = val
                    else:
                        c.diameter = val
                else:
                    setattr(c, key, val)
            conns.append(c)
        cfg.connectors = conns
        return cfg

    # ------------------------------------------------------------ edição
    def _invalidate(self):
        self.apply_btn.setEnabled(False)
        self.checks.setText("Clique em “Gerar e validar”.")
        self._timer.start()

    def _edited(self, *_):
        if self._loading or self._cfg is None:
            return
        self._cfg = self.config()
        self._invalidate()

    def _kind_changed(self, *_):
        if self._loading or self._cfg is None:
            return
        kind = self.kind.currentData()
        for c in self._cfg.connectors:
            if kind == "retangular" and c.kind != "retangular":
                c.width, c.length = c.diameter * 0.8, c.diameter * 1.6
            if kind == "ima" and c.kind != "ima":
                c.diameter, c.height = min(c.diameter, 8.0), 3.0
            c.kind = kind
        self._loading = True
        self._fill_table(self._cfg.connectors)
        self._loading = False
        self._edited()

    def _profile_changed(self, *_):
        if self._loading:
            return
        p = self.current_profile()
        fit = self.fit.currentData()
        if p.flexible and fit == FIT_PRESS:
            self.reason.setText(f"<span style='color:{theme.WARN}'>⚠ {p.name} é flexível: o ajuste de "
                                "pressão não é recomendado.</span>")
        self._loading = True
        self.clearance.setValue(p.clearance(fit))
        self.depth_clearance.setValue(p.depth_clearance)
        self.min_wall.setValue(p.min_wall)
        self._loading = False
        self._edited()

    def _add_row(self):
        if self._cfg is None:
            return
        src = self._cfg.connectors[-1] if self._cfg.connectors else Connector()
        c = copy.deepcopy(src)
        c.u += max(c.footprint_radius() * 2 + 2, 4)
        self._cfg.connectors.append(c)
        self._loading = True
        self._fill_table(self._cfg.connectors)
        self._loading = False
        self._invalidate()

    def _remove_row(self):
        if self._cfg is None or not self._cfg.connectors:
            return
        r = self.table.currentRow()
        r = r if r >= 0 else len(self._cfg.connectors) - 1
        del self._cfg.connectors[r]
        self._loading = True
        self._fill_table(self._cfg.connectors)
        self._loading = False
        self._invalidate()

    def _joint_changed(self, *_):
        jid = self.current_joint()
        if jid:
            self.joint_selected.emit(jid)

    def show_checks(self, build):
        rows = []
        for c in build.checks:
            color = theme.OK if c.ok else theme.ERR
            mark = "✓" if c.ok else "✗"
            rows.append(f"<span style='color:{color}'>{mark}</span> {c.label}"
                        f"<br><span style='color:{theme.TEXT_DIM}'>&nbsp;&nbsp;&nbsp;{c.detail}</span>")
        head = (f"<b style='color:{theme.OK}'>Esta ligação foi aprovada.</b>"
                if build.valid else
                f"<b style='color:{theme.ERR}'>Esta ligação não foi aprovada: ajuste o tamanho ou a posição.</b>")
        self.checks.setText(head + "<br>" + "<br>".join(rows))
