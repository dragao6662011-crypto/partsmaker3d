"""Painel de criação de bases e totens com textos em relevo ou gravados."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QListWidget,
    QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from ..bases.base_builder import ALIGNS, FACES, FLAT_SIDE_SHAPES, MODES, SHAPES, BaseSpec, TextSpec
from ..bases.fonts import default_font, system_fonts
from ..connectors.tolerance import FIT_PRESS, FIT_SLIDE, load_profiles
from . import theme
from .panels import section


def _spin(lo, hi, step=1.0, suffix=" mm", decimals=1) -> QDoubleSpinBox:
    b = QDoubleSpinBox()
    b.setRange(lo, hi)
    b.setDecimals(decimals)
    b.setSingleStep(step)
    b.setSuffix(suffix)
    b.setKeyboardTracking(False)
    return b


class BasePanel(QWidget):
    """Edita um ``BaseSpec``. Emite ``spec_changed`` (com atraso curto) a cada mudança."""

    spec_changed = Signal(object)  # BaseSpec
    confirmed = Signal()
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._spec = BaseSpec()
        self._loading = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(lambda: self.spec_changed.emit(self.spec()))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("Panel")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 8, 10, 10)

        self.target = QLabel("Base / Totem")
        self.target.setObjectName("Headline")
        self.target.setWordWrap(True)
        lay.addWidget(self.target)
        hint = QLabel("Escolha a forma, ajuste as medidas e adicione textos. "
                      "A prévia aparece em verde no 3D; nada é criado até você confirmar.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        # ------------------------------------------------------------ forma
        lay.addWidget(section("Forma"))
        self.form = QFormLayout()
        self.form.setLabelAlignment(Qt.AlignRight)
        self.shape = QComboBox()
        for key, label in SHAPES.items():
            self.shape.addItem(label, key)
        self.shape.currentIndexChanged.connect(self._shape_changed)
        self.form.addRow("Formato:", self.shape)
        self.width = _spin(2, 1000, 1)
        self.depth = _spin(1, 1000, 1)
        self.height = _spin(0.6, 1000, 1)
        self.sides = QSpinBox()
        self.sides.setRange(3, 24)
        self.sides.setKeyboardTracking(False)
        self.corner = _spin(0, 200, 0.5)
        self.corner.setToolTip("Arredonda os cantos vistos de cima")
        self.taper = _spin(0, 75, 1, "°")
        self.taper.setToolTip("Laterais inclinadas: o topo fica menor que a sola (pedestal). 0° = reta")
        self.chamfer = _spin(0, 50, 0.5)
        self.chamfer.setToolTip("Corta a quina do topo em linha reta. 0 = sem chanfro")
        self.chamfer_angle = _spin(5, 85, 5, "°")
        self.chamfer_angle.setToolTip("Ângulo do chanfro em relação à horizontal (45° é o mais comum)")
        self.lean = _spin(0, 45, 1, "°")
        self.lean.setToolTip("Inclina a placa para trás, com a sola sempre plana na mesa")
        self.form.addRow("Largura:", self.width)
        self.form.addRow("Profundidade:", self.depth)
        self.form.addRow("Altura:", self.height)
        self.form.addRow("Lados:", self.sides)
        self.form.addRow("Cantos arredondados:", self.corner)
        self.form.addRow("Inclinação das laterais:", self.taper)
        self.form.addRow("Chanfro do topo:", self.chamfer)
        self.form.addRow("Ângulo do chanfro:", self.chamfer_angle)
        self.form.addRow("Inclinar para trás:", self.lean)
        for w in (self.width, self.depth, self.height, self.corner, self.taper, self.chamfer,
                  self.chamfer_angle, self.lean):
            w.valueChanged.connect(self._changed)
        self.sides.valueChanged.connect(self._changed)
        lay.addLayout(self.form)

        # ------------------------------------------------------------ posição
        lay.addWidget(section("Posição"))
        self.pos_form = QFormLayout()
        self.pos_form.setLabelAlignment(Qt.AlignRight)
        self.off_x = _spin(-2000, 2000, 1)
        self.off_x.setToolTip("Mover a base para a esquerda/direita em relação ao boneco")
        self.off_y = _spin(-2000, 2000, 1)
        self.off_y.setToolTip("Mover a base para a frente/trás em relação ao boneco")
        self.rot = _spin(-180, 180, 5, "°")
        self.rot.setToolTip("Girar a base em volta do boneco (vista de cima)")
        self.seat = QCheckBox("Boneco apoiado na base (altura automática)")
        self.seat.setToolTip("Encosta o topo da base (ou o fundo do rebaixo) na sola do boneco")
        self.off_z = _spin(-2000, 2000, 1)
        self.off_z.setToolTip("Altura da sola da base")
        self.center_btn = QPushButton("Centralizar sob o boneco")
        self.center_btn.clicked.connect(self._center)
        self.pos_form.addRow("Esquerda/direita:", self.off_x)
        self.pos_form.addRow("Frente/trás:", self.off_y)
        self.pos_form.addRow("Girar a base:", self.rot)
        self.pos_form.addRow(self.seat)
        self.pos_form.addRow("Altura da sola:", self.off_z)
        self.pos_form.addRow(self.center_btn)
        for w in (self.off_x, self.off_y, self.rot, self.off_z):
            w.valueChanged.connect(self._changed)
        self.seat.toggled.connect(self._seat_toggled)
        lay.addLayout(self.pos_form)

        # ------------------------------------------------------------ encaixe
        self.fit_title = section("Encaixe do boneco")
        lay.addWidget(self.fit_title)
        self.fit_box = QWidget()
        ff = QFormLayout(self.fit_box)
        ff.setContentsMargins(0, 0, 0, 0)
        ff.setLabelAlignment(Qt.AlignRight)
        self.pocket = QCheckBox("Rebaixo com o formato dos pés")
        self.pocket.setToolTip("Cava na base o contorno exato dos pés (com folga), para o boneco encaixar")
        self.pocket_depth = _spin(0.4, 50, 0.5)
        self.pins = QCheckBox("Pino em cada pé")
        self.pins.setToolTip("Pino na base e furo no pé do boneco, no meio de cada pé")
        self.pin_d = _spin(0, 20, 0.5)
        self.pin_d.setSpecialValueText("automático")
        self.pin_d.setToolTip("Diâmetro do pino. Automático: o maior que cabe com parede segura")
        self.pin_h = _spin(1, 50, 0.5)
        self.profile = QComboBox()
        for prof in load_profiles():
            self.profile.addItem(prof.name, prof.name)
        self.fit_kind = QComboBox()
        self.fit_kind.addItem("Deslizante (monta e desmonta)", FIT_SLIDE)
        self.fit_kind.addItem("Pressão (fica preso)", FIT_PRESS)
        ff.addRow(self.pocket)
        ff.addRow("Profundidade do rebaixo:", self.pocket_depth)
        ff.addRow(self.pins)
        ff.addRow("Diâmetro do pino:", self.pin_d)
        ff.addRow("Altura do pino:", self.pin_h)
        ff.addRow("Material:", self.profile)
        ff.addRow("Ajuste:", self.fit_kind)
        self.fit_form = ff
        for w in (self.pocket, self.pins):
            w.toggled.connect(self._fit_toggled)
        for w in (self.pocket_depth, self.pin_d, self.pin_h):
            w.valueChanged.connect(self._changed)
        for w in (self.profile, self.fit_kind):
            w.currentIndexChanged.connect(self._changed)
        lay.addWidget(self.fit_box)

        # ------------------------------------------------------------ textos
        lay.addWidget(section("Textos"))
        self.text_list = QListWidget()
        self.text_list.setMaximumHeight(84)
        self.text_list.currentRowChanged.connect(self._load_text)
        lay.addWidget(self.text_list)
        row = QHBoxLayout()
        self.add_text_btn = QPushButton(theme.icon("text"), "Adicionar texto")
        self.add_text_btn.clicked.connect(self.add_text)
        self.del_text_btn = QPushButton(theme.icon("trash"), "Remover")
        self.del_text_btn.clicked.connect(self.remove_text)
        row.addWidget(self.add_text_btn, 1)
        row.addWidget(self.del_text_btn)
        lay.addLayout(row)

        self.text_editor = QWidget()
        tf = QFormLayout(self.text_editor)
        tf.setContentsMargins(0, 0, 0, 0)
        tf.setLabelAlignment(Qt.AlignRight)
        self.t_text = QPlainTextEdit()
        self.t_text.setPlaceholderText("Digite o texto (Enter quebra a linha)")
        self.t_text.setMaximumHeight(56)
        self.t_text.textChanged.connect(self._text_changed)
        self.t_font = QComboBox()
        self.t_font.setEditable(True)
        self.t_font.setInsertPolicy(QComboBox.NoInsert)
        self.t_font.setMaxVisibleItems(20)
        self.t_font.currentIndexChanged.connect(self._text_changed)
        self.t_mode = QComboBox()
        for k, label in MODES.items():
            self.t_mode.addItem(label, k)
        self.t_face = QComboBox()
        for k, (label, _d) in FACES.items():
            self.t_face.addItem(label, k)
        self.t_align = QComboBox()
        for k, label in ALIGNS.items():
            self.t_align.addItem(label, k)
        self.t_size = _spin(0.5, 500, 0.5)
        self.t_size.setToolTip("Altura das letras maiúsculas")
        self.t_depth = _spin(0.1, 100, 0.2)
        self.t_u = _spin(-1000, 1000, 1)
        self.t_v = _spin(-1000, 1000, 1)
        self.t_rot = _spin(-180, 180, 5, "°")
        self.t_spacing = _spin(-20, 50, 0.2)
        tf.addRow("Texto:", self.t_text)
        tf.addRow("Fonte:", self.t_font)
        tf.addRow("Tipo:", self.t_mode)
        tf.addRow("Face:", self.t_face)
        tf.addRow("Altura das letras:", self.t_size)
        tf.addRow("Relevo / profundidade:", self.t_depth)
        tf.addRow("Mover na horizontal:", self.t_u)
        tf.addRow("Mover na vertical:", self.t_v)
        tf.addRow("Girar:", self.t_rot)
        tf.addRow("Espaço entre letras:", self.t_spacing)
        tf.addRow("Alinhamento:", self.t_align)
        for c in (self.t_mode, self.t_face, self.t_align):
            c.currentIndexChanged.connect(self._text_changed)
        for w in (self.t_size, self.t_depth, self.t_u, self.t_v, self.t_rot, self.t_spacing):
            w.valueChanged.connect(self._text_changed)
        lay.addWidget(self.text_editor)

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.RichText)
        lay.addWidget(self.info)
        lay.addStretch(1)
        body.setLayout(lay)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        btns = QHBoxLayout()
        btns.setContentsMargins(10, 4, 10, 10)
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setShortcut("Esc")
        self.cancel_btn.clicked.connect(self.cancelled)
        self.ok_btn = QPushButton(theme.icon("base"), "Criar")
        self.ok_btn.setObjectName("Primary")
        self.ok_btn.clicked.connect(self.confirmed)
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.ok_btn, 1)
        outer.addLayout(btns)
        self._fonts_loaded = False
        self._anchor = None  # centro (x, y) da pegada do boneco, ou None

    # ------------------------------------------------------------ fontes
    def _ensure_fonts(self) -> None:
        if self._fonts_loaded:
            return
        self._fonts_loaded = True
        self._loading = True
        try:
            for name in system_fonts():
                self.t_font.addItem(name, name)
        finally:
            self._loading = False

    def _select_font(self, name: str | None) -> None:
        name = name or default_font()
        i = self.t_font.findData(name)
        if i < 0 and name:
            self.t_font.addItem(name, name)
            i = self.t_font.count() - 1
        self.t_font.setCurrentIndex(max(i, 0))

    # ------------------------------------------------------------ estado
    def start(self, spec: BaseSpec, title: str, editing: bool = False, anchor=None) -> None:
        """``anchor``: centro (x, y) do boneco; as posições são mostradas em relação a ele."""
        self._ensure_fonts()
        self._spec = spec
        self._anchor = None if anchor is None else (float(anchor[0]), float(anchor[1]))
        self.target.setText(title)
        self.ok_btn.setText("Atualizar" if editing else "Criar")
        self.ok_btn.setToolTip("Aplicar as mudanças na peça" if editing else "Criar a peça no projeto")
        self._loading = True
        try:
            self.shape.setCurrentIndex(max(0, self.shape.findData(spec.shape)))
            self.width.setValue(spec.width)
            self.depth.setValue(spec.depth)
            self.height.setValue(spec.height)
            self.sides.setValue(int(spec.sides))
            self.corner.setValue(spec.corner_radius)
            self.taper.setValue(spec.taper)
            self.chamfer.setValue(spec.chamfer)
            self.chamfer_angle.setValue(spec.chamfer_angle)
            self.lean.setValue(spec.lean)
            ax, ay = self._anchor or (0.0, 0.0)
            self.off_x.setValue(spec.center[0] - ax)
            self.off_y.setValue(spec.center[1] - ay)
            self.off_z.setValue(spec.center[2])
            self.rot.setValue(spec.rotation)
            has_target = self._anchor is not None and bool(spec.target_id)
            self.seat.setChecked(spec.seat and has_target)
            self.pocket.setChecked(spec.pocket)
            self.pocket_depth.setValue(spec.pocket_depth)
            self.pins.setChecked(spec.pins)
            self.pin_d.setValue(spec.pin_diameter)
            self.pin_h.setValue(spec.pin_height)
            self.profile.setCurrentIndex(max(0, self.profile.findData(spec.profile)))
            self.fit_kind.setCurrentIndex(max(0, self.fit_kind.findData(spec.fit)))
            self._update_rows()
            self.text_list.clear()
            for t in spec.texts:
                if not t.font:
                    t.font = default_font()
                self.text_list.addItem(self._text_label(t))
        finally:
            self._loading = False
        self.text_list.setCurrentRow(0 if spec.texts else -1)
        self._load_text(self.text_list.currentRow())
        self.set_info("")
        self.spec_changed.emit(self.spec())

    def spec(self) -> BaseSpec:
        s = self._spec
        ax, ay = self._anchor or (0.0, 0.0)
        has_target = self._anchor is not None and bool(s.target_id)
        return BaseSpec(
            shape=self.shape.currentData(), width=self.width.value(), depth=self.depth.value(),
            height=self.height.value(), sides=self.sides.value(), corner_radius=self.corner.value(),
            taper=self.taper.value(), chamfer=self.chamfer.value(), chamfer_angle=self.chamfer_angle.value(),
            lean=self.lean.value() if self.shape.currentData() == "totem" else 0.0,
            center=(ax + self.off_x.value(), ay + self.off_y.value(), self.off_z.value()),
            rotation=self.rot.value(), texts=[TextSpec(**vars(t)) for t in s.texts],
            target_id=s.target_id if has_target else None, seat=self.seat.isChecked() and has_target,
            pocket=self.pocket.isChecked() and has_target, pocket_depth=self.pocket_depth.value(),
            pins=self.pins.isChecked() and has_target, pin_diameter=self.pin_d.value(),
            pin_height=self.pin_h.value(), profile=self.profile.currentData() or "PLA",
            fit=self.fit_kind.currentData() or FIT_SLIDE,
        )

    def set_seat_height(self, z: float) -> None:
        """Mostra a altura calculada (altura automática) sem disparar outra prévia."""
        self._loading = True
        try:
            self.off_z.setValue(z)
        finally:
            self._loading = False

    def set_info(self, html: str, ok: bool = True) -> None:
        self.info.setText(html)
        self.ok_btn.setEnabled(ok)

    # ------------------------------------------------------------ forma
    def _update_rows(self) -> None:
        shape = self.shape.currentData()
        rows = {
            self.depth: shape != "redonda",
            self.sides: shape == "poligono",
            self.corner: shape in ("retangular", "totem"),
            self.lean: shape == "totem",
        }
        for w, visible in rows.items():
            self.form.setRowVisible(w, visible)
        has_target = self._anchor is not None and bool(self._spec.target_id)
        self.fit_title.setVisible(has_target)
        self.fit_box.setVisible(has_target)
        self.seat.setVisible(has_target)
        self.center_btn.setVisible(has_target)
        self.pos_form.labelForField(self.off_x).setText("Esquerda/direita:" if has_target else "Posição X:")
        self.pos_form.labelForField(self.off_y).setText("Frente/trás:" if has_target else "Posição Y:")
        self.off_z.setEnabled(not self.seat.isChecked())
        self.fit_form.setRowVisible(self.pocket_depth, self.pocket.isChecked())
        for w in (self.pin_d, self.pin_h):
            self.fit_form.setRowVisible(w, self.pins.isChecked())
        self.fit_form.setRowVisible(self.profile, self.pocket.isChecked() or self.pins.isChecked())
        self.fit_form.setRowVisible(self.fit_kind, self.pocket.isChecked() or self.pins.isChecked())
        self.form.labelForField(self.width).setText("Diâmetro:" if shape in ("redonda", "poligono") else "Largura:")
        self.form.labelForField(self.depth).setText("Espessura:" if shape == "totem" else "Profundidade:")

    def _shape_changed(self, *_):
        if self._loading:
            return
        shape = self.shape.currentData()
        self._loading = True
        try:
            if shape == "totem" and self.height.value() < self.width.value():
                t = BaseSpec.totem()
                for w, v in ((self.width, t.width), (self.depth, t.depth), (self.height, t.height),
                             (self.chamfer, t.chamfer), (self.lean, t.lean)):
                    w.setValue(v)
                for txt in self._spec.texts:
                    if txt.face == "topo":
                        txt.face = "frente"
            elif shape != "totem" and self.height.value() > max(self.width.value(), self.depth.value()):
                b = BaseSpec()
                for w, v in ((self.width, b.width), (self.depth, b.depth), (self.height, b.height)):
                    w.setValue(v)
            if shape not in FLAT_SIDE_SHAPES:
                half = (self.width.value() if shape == "redonda" else self.depth.value()) / 2
                for txt in self._spec.texts:
                    if txt.face != "topo":
                        txt.face = "topo"
                        if self._spec.target_id:  # perto da borda da frente, longe dos pés
                            txt.offset_v = -(half - txt.size * 1.3)
            self._update_rows()
        finally:
            self._loading = False
        self._load_text(self.text_list.currentRow())
        self._changed()

    def _changed(self, *_):
        if not self._loading:
            self._timer.start()

    def _seat_toggled(self, *_):
        self._update_rows()
        self._changed()

    def _fit_toggled(self, *_):
        if self.pocket.isChecked() and not self.seat.isChecked():
            self.seat.setChecked(True)
        self._update_rows()
        self._changed()

    def _center(self):
        self._loading = True
        try:
            self.off_x.setValue(0.0)
            self.off_y.setValue(0.0)
        finally:
            self._loading = False
        self._changed()

    # ------------------------------------------------------------ textos
    @staticmethod
    def _text_label(t: TextSpec) -> str:
        first = t.text.strip().splitlines()[0] if t.text.strip() else "(vazio)"
        return f"{first[:22]}  ·  {MODES[t.mode].split()[0]}, {FACES[t.face][0].lower()}"

    def add_text(self) -> None:
        shape = self.shape.currentData()
        face = "frente" if shape == "totem" else "topo"
        size = max(3.0, min(10.0, self.height.value() * 0.6 if face == "frente" else self.depth.value() * 0.3))
        t = TextSpec(text="TEXTO", font=self.t_font.currentData() or default_font(), face=face, size=round(size, 1),
                     depth=1.0, offset_v=-(len(self._spec.texts) * size * 1.6))
        self._spec.texts.append(t)
        self.text_list.addItem(self._text_label(t))
        self.text_list.setCurrentRow(self.text_list.count() - 1)
        self.t_text.setFocus()
        self.t_text.selectAll()
        self._changed()

    def remove_text(self) -> None:
        i = self.text_list.currentRow()
        if 0 <= i < len(self._spec.texts):
            del self._spec.texts[i]
            self.text_list.takeItem(i)
            self._load_text(self.text_list.currentRow())
            self._changed()

    def _load_text(self, i: int) -> None:
        has = 0 <= i < len(self._spec.texts)
        self.text_editor.setVisible(has)
        self.del_text_btn.setEnabled(has)
        if not has:
            return
        t = self._spec.texts[i]
        self._loading = True
        try:
            if self.t_text.toPlainText() != t.text:
                self.t_text.setPlainText(t.text)
            self._select_font(t.font)
            self.t_mode.setCurrentIndex(max(0, self.t_mode.findData(t.mode)))
            self.t_face.setCurrentIndex(max(0, self.t_face.findData(t.face)))
            self.t_align.setCurrentIndex(max(0, self.t_align.findData(t.align)))
            flat = self.shape.currentData() in FLAT_SIDE_SHAPES
            model = self.t_face.model()
            for row in range(self.t_face.count()):
                item = model.item(row)
                item.setEnabled(flat or self.t_face.itemData(row) == "topo")
            self.t_size.setValue(t.size)
            self.t_depth.setValue(t.depth)
            self.t_u.setValue(t.offset_u)
            self.t_v.setValue(t.offset_v)
            self.t_rot.setValue(t.rotation)
            self.t_spacing.setValue(t.spacing)
        finally:
            self._loading = False

    def _text_changed(self, *_):
        if self._loading:
            return
        i = self.text_list.currentRow()
        if not 0 <= i < len(self._spec.texts):
            return
        t = self._spec.texts[i]
        t.text = self.t_text.toPlainText()
        t.font = self.t_font.currentData() or self.t_font.currentText()
        t.mode = self.t_mode.currentData()
        t.face = self.t_face.currentData()
        t.align = self.t_align.currentData()
        t.size = self.t_size.value()
        t.depth = self.t_depth.value()
        t.offset_u = self.t_u.value()
        t.offset_v = self.t_v.value()
        t.rotation = self.t_rot.value()
        t.spacing = self.t_spacing.value()
        self.text_list.item(i).setText(self._text_label(t))
        self._changed()
