"""Painel "Separar em partes": cores das partes, ferramentas de pincel e aprovação."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from ..segmentation.brush import TOOLS
from . import theme

TOOL_TIPS = {
    "girar": "Girar a câmera com o botão esquerdo (o botão direito sempre gira)",
    "pincel": "Pinta onde você arrasta, só na superfície ligada ao ponto clicado",
    "inteligente": "Como o pincel, mas para nas dobras da malha: segue bordas de cabelo, roupa, sapato",
    "balde": "Clique numa área: preenche toda a região da mesma cor até as dobras",
    "retangulo": "Arraste um retângulo: pinta tudo o que está virado para você dentro dele",
    "laco": "Desenhe uma forma livre: pinta tudo o que está virado para você dentro dela",
    "contorno": "Passe o mouse: aparece uma linha que dá a volta na parte, seguindo as bordas. Clique num "
                "limite (ex.: topo da bota) e depois no outro (a sola): tudo entre os dois fica com a cor",
    "ia": "Clique numa parte (cabelo, chapéu, braço, sapato): a IA reconhece ela inteira, frente e costas, "
          "e pinta com a cor escolhida. Clique de novo no mesmo lugar para pegar uma região maior",
}


def _swatch(rgb) -> QIcon:
    pm = QPixmap(16, 16)
    pm.fill(QColor.fromRgbF(*rgb))
    return QIcon(pm)


class SegmentPanel(QWidget):
    part_selected = Signal(int)
    part_added = Signal()
    part_removed = Signal(int)
    part_renamed = Signal(int, str)
    part_recolored = Signal(int, object)
    tool_changed = Signal(str, float)  # ferramenta, raio (mm)
    undo_requested = Signal()
    redo_requested = Signal()
    resuggest_requested = Signal()
    confirmed = Signal()
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._loading = False
        self._size_mm = 100.0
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

        self.title = QLabel("Separar em partes")
        self.title.setObjectName("Headline")
        self.title.setWordWrap(True)
        lay.addWidget(self.title)
        hint = QLabel("Cada cor vira uma peça. O programa já pintou o que reconheceu; confira girando o modelo "
                      "(botão direito) e corrija com o pincel. O corte segue a fronteira entre as cores.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        # --- sugestão pelas cores do arquivo (só aparece se o arquivo tem cores)
        self.color_box = QWidget()
        cl = QVBoxLayout(self.color_box)
        cl.setContentsMargins(0, 4, 0, 4)
        cl.addWidget(self._section("Cores do arquivo"))
        chint = QLabel("O arquivo tem cores. Cada bloco de cor vira uma parte: a pele do rosto e a do braço, "
                       "separadas pela roupa, viram duas peças.")
        chint.setObjectName("Hint")
        chint.setWordWrap(True)
        cl.addWidget(chint)
        cform2 = QFormLayout()
        cform2.setContentsMargins(0, 0, 0, 0)
        self.suggest_mode = QComboBox()
        self.suggest_mode.addItem("Pelas cores do arquivo", "cores")
        self.suggest_mode.addItem("Pela forma do personagem", "forma")
        self.suggest_mode.setToolTip("Como o programa pinta as partes ao sugerir")
        cform2.addRow("Sugerir:", self.suggest_mode)
        self.color_diff = QSpinBox()
        self.color_diff.setRange(5, 80)
        self.color_diff.setValue(22)
        self.color_diff.setToolTip("Cores mais parecidas que isso contam como a mesma cor (sombras da textura). "
                                   "Aumente se uma cor se dividiu em várias; diminua se duas cores se juntaram.")
        cform2.addRow("Juntar cores parecidas:", self.color_diff)
        self.min_spot = QDoubleSpinBox()
        self.min_spot.setRange(0.0, 20.0)
        self.min_spot.setSingleStep(0.5)
        self.min_spot.setDecimals(1)
        self.min_spot.setSuffix(" %")
        self.min_spot.setValue(0.5)
        self.min_spot.setToolTip("Blocos de cor menores que essa parte da superfície (botões, olhos, sardas) "
                                 "ficam com a cor em volta em vez de virar peça")
        cform2.addRow("Ignorar manchas até:", self.min_spot)
        cl.addLayout(cform2)
        apply_colors = QPushButton("Aplicar")
        apply_colors.setToolTip("Descarta a pintura atual e pinta de novo com estas opções")
        apply_colors.clicked.connect(self.resuggest_requested)
        cl.addWidget(apply_colors)
        self.color_box.setVisible(False)
        lay.addWidget(self.color_box)

        # --- partes (cores)
        lay.addWidget(self._section("Partes"))
        self.parts = QListWidget()
        self.parts.setMaximumHeight(190)
        self.parts.currentRowChanged.connect(self._row_changed)
        self.parts.itemChanged.connect(self._renamed)
        self.parts.itemDoubleClicked.connect(lambda it: self.parts.editItem(it))
        lay.addWidget(self.parts)
        row = QHBoxLayout()
        add = QPushButton("+ Nova cor")
        add.setToolTip("Criar uma parte nova (ex.: vaso, chapéu, espada) e pintá-la")
        add.clicked.connect(self.part_added)
        rem = QPushButton("− Remover")
        rem.setToolTip("Remover a cor: a área dela passa para as partes vizinhas")
        rem.clicked.connect(lambda: self.parts.currentRow() >= 0 and self.part_removed.emit(self.parts.currentRow()))
        color = QPushButton("Cor…")
        color.clicked.connect(self._pick_color)
        row.addWidget(add)
        row.addWidget(rem)
        row.addWidget(color)
        lay.addLayout(row)

        # --- ferramentas
        lay.addWidget(self._section("Ferramentas"))
        grid = QGridLayout()
        self.tool_group = QButtonGroup(self)
        self.tool_buttons = {}
        tools = [("girar", "Girar")] + list(TOOLS.items())
        for i, (key, label) in enumerate(tools):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setToolTip(TOOL_TIPS[key])
            self.tool_group.addButton(b)
            self.tool_buttons[key] = b
            b.clicked.connect(self._emit_tool)
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        self.tool_buttons["pincel"].setChecked(True)
        self.tool_buttons["ia"].setVisible(False)  # aparece quando a IA estiver pronta
        self.contour_tip = QCheckBox("Contorno até a ponta (um limite só)")
        self.contour_tip.setToolTip("Para mão, pé, ponta do chapéu: clique no limite e depois do lado que "
                                    "quer pintar; pinta tudo até a ponta")
        self.contour_tip.setVisible(False)
        lay.addWidget(self.contour_tip)
        # direção da linha do Contorno: previsível (horizontal) por padrão
        self.contour_box = QWidget()
        cform = QFormLayout(self.contour_box)
        cform.setContentsMargins(0, 0, 0, 0)
        self.contour_dir = QComboBox()
        self.contour_dir.addItem("Horizontal (reta, nível do chão)", "horizontal")
        self.contour_dir.addItem("Vertical (de frente para você)", "vertical")
        self.contour_dir.addItem("Automática (atravessa a peça)", "auto")
        self.contour_dir.setToolTip("Para onde a linha do contorno aponta. Horizontal serve para pernas, "
                                    "botas, vaso, pescoço; Automática tenta ficar atravessada na peça (braço inclinado)")
        cform.addRow("Linha:", self.contour_dir)
        self.contour_tilt = QSlider(Qt.Horizontal)
        self.contour_tilt.setRange(-80, 80)
        self.contour_tilt.setValue(0)
        self.contour_tilt.setToolTip("Inclina a linha na tela (teclas [ e ] também inclinam)")
        self.contour_tilt_label = QLabel("0°")
        self.contour_tilt.valueChanged.connect(lambda v: self.contour_tilt_label.setText(f"{v}°"))
        trow = QHBoxLayout()
        trow.setContentsMargins(0, 0, 0, 0)
        trow.addWidget(self.contour_tilt, 1)
        trow.addWidget(self.contour_tilt_label)
        tw = QWidget()
        tw.setLayout(trow)
        cform.addRow("Inclinar:", tw)
        self.contour_msg = QLabel()
        self.contour_msg.setWordWrap(True)
        cform.addRow(self.contour_msg)
        self.contour_box.setVisible(False)
        lay.addWidget(self.contour_box)
        self.erase = QCheckBox("Apagar (a área volta para a parte vizinha)")
        self.erase.setToolTip("Com qualquer ferramenta: em vez de pintar com a cor escolhida, apaga")
        lay.addWidget(self.erase)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.size = QSlider(Qt.Horizontal)
        self.size.setRange(1, 100)
        self.size.setValue(12)
        self.size.valueChanged.connect(self._emit_tool)
        self.size_label = QLabel()
        srow = QHBoxLayout()
        srow.addWidget(self.size, 1)
        srow.addWidget(self.size_label)
        w = QWidget()
        w.setLayout(srow)
        srow.setContentsMargins(0, 0, 0, 0)
        form.addRow("Tamanho:", w)
        self.angle = QSlider(Qt.Horizontal)
        self.angle.setRange(5, 90)
        self.angle.setValue(30)
        self.angle.setToolTip("Pincel inteligente e balde param em dobras mais fechadas que este ângulo")
        self.angle_label = QLabel()
        self.angle.valueChanged.connect(lambda v: self.angle_label.setText(f"{v}°"))
        arow = QHBoxLayout()
        arow.addWidget(self.angle, 1)
        arow.addWidget(self.angle_label)
        w2 = QWidget()
        w2.setLayout(arow)
        arow.setContentsMargins(0, 0, 0, 0)
        form.addRow("Dobras:", w2)
        lay.addLayout(form)
        self.angle_label.setText(f"{self.angle.value()}°")

        urow = QHBoxLayout()
        self.undo_btn = QPushButton(theme.icon("undo"), "Desfazer")
        self.undo_btn.clicked.connect(self.undo_requested)
        self.redo_btn = QPushButton(theme.icon("redo"), "Refazer")
        self.redo_btn.clicked.connect(self.redo_requested)
        again = QPushButton("Sugerir de novo")
        again.setToolTip("Descarta a pintura e pede uma nova identificação automática")
        again.clicked.connect(self.resuggest_requested)
        urow.addWidget(self.undo_btn)
        urow.addWidget(self.redo_btn)
        urow.addWidget(again)
        lay.addLayout(urow)
        for seq, sig in (("Ctrl+Z", self.undo_requested), ("Ctrl+Y", self.redo_requested)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(sig)
        self.shortcuts = self.findChildren(QShortcut)

        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.notes.setTextFormat(Qt.RichText)
        lay.addWidget(self.notes)
        self.then_connectors = QCheckBox("Depois de separar, abrir a tela de encaixes")
        self.then_connectors.setChecked(True)
        lay.addWidget(self.then_connectors)
        brow = QHBoxLayout()
        self.ok_btn = QPushButton(theme.icon("cut"), "Separar peças")
        self.ok_btn.setObjectName("Primary")
        self.ok_btn.setShortcut("Return")
        self.ok_btn.clicked.connect(self.confirmed)
        cancel = QPushButton("Cancelar")
        cancel.setShortcut("Esc")
        cancel.clicked.connect(self.cancelled)
        brow.addWidget(self.ok_btn, 1)
        brow.addWidget(cancel)
        lay.addLayout(brow)
        lay.addStretch(1)

    @staticmethod
    def _section(text):
        lab = QLabel(text.upper())
        lab.setObjectName("SectionTitle")
        return lab

    # -------------------------------------------------------------- dados
    def start(self, name: str, size_mm: float):
        self.title.setText(f"Separar em partes: {name}")
        self._size_mm = max(size_mm, 1.0)
        self._emit_tool()

    def set_parts(self, parts, counts, select: int | None = None):
        self._loading = True
        cur = self.parts.currentRow() if select is None else select
        self.parts.clear()
        total = max(int(sum(counts)), 1)
        for i, p in enumerate(parts):
            it = QListWidgetItem(_swatch(p.color), p.name)
            it.setFlags(it.flags() | Qt.ItemIsEditable)
            pct = 100.0 * counts[i] / total if i < len(counts) else 0.0
            it.setToolTip(f"{pct:.0f}% da superfície")
            self.parts.addItem(it)
        self._loading = False
        self.parts.setCurrentRow(min(max(cur, 0), len(parts) - 1) if parts else -1)

    def set_has_colors(self, has: bool, mode: str = "cores"):
        self.color_box.setVisible(has)
        i = self.suggest_mode.findData(mode)
        if i >= 0:
            self.suggest_mode.setCurrentIndex(i)

    def color_options(self) -> dict:
        return {"mode": self.suggest_mode.currentData(), "max_diff": float(self.color_diff.value()),
                "min_percent": float(self.min_spot.value())}

    def set_ai_ready(self, ready: bool):
        b = self.tool_buttons["ia"]
        b.setVisible(ready)
        if not ready and b.isChecked():
            self.set_tool("pincel")

    def set_contour_msg(self, text: str, warn: bool = False):
        color = theme.WARN if warn else theme.OK
        self.contour_msg.setText(f"<span style='color:{color}'>{'⚠ ' if warn else ''}{text}</span>")

    def set_notes(self, notes):
        html = "<br>".join(f"<span style='color:{theme.WARN}'>⚠ {n}</span>" for n in notes)
        self.notes.setText(html)

    def current_part(self) -> int:
        return self.parts.currentRow()

    def tool(self) -> str:
        for k, b in self.tool_buttons.items():
            if b.isChecked():
                return k
        return "pincel"

    def radius_mm(self) -> float:
        # escala logarítmica: de 0,3% a 25% do tamanho do modelo
        t = (self.size.value() - 1) / 99.0
        return float(self._size_mm * 0.003 * (0.25 / 0.003) ** t)

    def max_angle(self) -> float:
        return float(self.angle.value())

    def set_tool(self, key: str):
        self.tool_buttons[key].setChecked(True)
        self._emit_tool()

    def _emit_tool(self, *_):
        self.contour_tip.setVisible(self.tool() == "contorno")
        self.contour_box.setVisible(self.tool() == "contorno")
        r = self.radius_mm()
        self.size_label.setText(f"{r:.1f} mm")
        self.tool_changed.emit(self.tool(), r)

    def _row_changed(self, row):
        if not self._loading and row >= 0:
            self.part_selected.emit(row)

    def _renamed(self, item):
        if self._loading:
            return
        name = item.text().strip()
        if name:
            self.part_renamed.emit(self.parts.row(item), name)

    def _pick_color(self):
        row = self.parts.currentRow()
        if row < 0:
            return
        c = QColorDialog.getColor(parent=self)
        if c.isValid():
            self.part_recolored.emit(row, (c.redF(), c.greenF(), c.blueF()))
