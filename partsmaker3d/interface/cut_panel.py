"""Painel do corte por plano."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
    QVBoxLayout, QWidget,
)

from ..cutting.plane_cut import CutPlane, PlaneControls, controls_from_plane, plane_from_controls, side_names
from . import theme

SLIDER_STEPS = 1000


class CutPanel(QWidget):
    """Controles do plano. Emite ``plane_changed`` sempre que o plano muda."""

    plane_changed = Signal(object)  # CutPlane
    preview_toggled = Signal(bool)
    confirmed = Signal()
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._bounds = np.array([[0, 0, 0], [1, 1, 1]], float)
        self._updating = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        self.target = QLabel("—")
        self.target.setObjectName("Headline")
        self.target.setWordWrap(True)
        lay.addWidget(self.target)
        hint = QLabel("Arraste o plano laranja no 3D (o centro move, a seta gira) "
                      "ou use os controles abaixo. Nada é alterado até você clicar em Cortar.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        # eixo
        axis_row = QHBoxLayout()
        self.axis_group = QButtonGroup(self)
        self.axis_buttons = {}
        for ax, label, tip in (("z", "Horizontal (Z)", "Corta na altura: cabeça, cintura, pernas"),
                               ("x", "Lateral (X)", "Corta da esquerda para a direita: braços"),
                               ("y", "Frente/trás (Y)", "Corta separando frente e costas")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setToolTip(tip)
            self.axis_group.addButton(b)
            self.axis_buttons[ax] = b
            axis_row.addWidget(b)
            b.clicked.connect(lambda _=False, a=ax: self._set_axis(a))
        lay.addLayout(axis_row)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        pos_row = QHBoxLayout()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, SLIDER_STEPS)
        self.slider.valueChanged.connect(self._slider_moved)
        self.position = QDoubleSpinBox()
        self.position.setDecimals(2)
        self.position.setSuffix(" mm")
        self.position.setSingleStep(0.5)
        self.position.setKeyboardTracking(False)
        self.position.valueChanged.connect(self._controls_changed)
        pos_row.addWidget(self.slider, 1)
        pos_row.addWidget(self.position)
        form.addRow("Posição:", self._wrap(pos_row))
        self.tilt_a = self._angle_box()
        self.tilt_b = self._angle_box()
        form.addRow("Inclinação 1:", self.tilt_a)
        form.addRow("Inclinação 2:", self.tilt_b)
        lay.addLayout(form)

        row = QHBoxLayout()
        self.flip = QPushButton(theme.icon("rotate"), "Inverter lado")
        self.flip.setToolTip("Troca qual lado fica com o nome e a cor originais")
        self.flip.clicked.connect(self._flip)
        self.reset = QPushButton("Endireitar")
        self.reset.setToolTip("Zerar as inclinações e centralizar o plano")
        self.reset.clicked.connect(self._reset)
        row.addWidget(self.flip)
        row.addWidget(self.reset)
        lay.addLayout(row)

        self.preview = QCheckBox("Mostrar prévia das duas partes")
        self.preview.setChecked(True)
        self.preview.toggled.connect(self.preview_toggled)
        lay.addWidget(self.preview)

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.RichText)
        lay.addWidget(self.info)

        btns = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setShortcut("Esc")
        self.cancel_btn.clicked.connect(self.cancelled)
        self.ok_btn = QPushButton(theme.icon("cut"), "Cortar")
        self.ok_btn.setObjectName("Primary")
        self.ok_btn.setToolTip("Confirmar o corte (Enter)")
        self.ok_btn.setShortcut("Return")
        self.ok_btn.clicked.connect(self.confirmed)
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.ok_btn, 1)
        lay.addLayout(btns)
        lay.addStretch(1)

    @staticmethod
    def _wrap(layout):
        w = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    def _angle_box(self) -> QDoubleSpinBox:
        b = QDoubleSpinBox()
        b.setRange(-80, 80)
        b.setDecimals(1)
        b.setSingleStep(5)
        b.setSuffix("°")
        b.setKeyboardTracking(False)
        b.valueChanged.connect(self._controls_changed)
        return b

    # ------------------------------------------------------------ estado
    def start(self, part_name: str, bounds, controls: PlaneControls | None = None) -> None:
        self._bounds = np.asarray(bounds, float)
        self.target.setText(f"Cortar “{part_name}”")
        c = controls or PlaneControls(axis="z", position=float(self._bounds.mean(axis=0)[2]))
        self.set_controls(c)
        self._emit()

    def controls(self) -> PlaneControls:
        ax = next((a for a, b in self.axis_buttons.items() if b.isChecked()), "z")
        return PlaneControls(ax, self.position.value(), self.tilt_a.value(), self.tilt_b.value(), self._flipped)

    def plane(self) -> CutPlane:
        return plane_from_controls(self._bounds, self.controls())

    def set_controls(self, c: PlaneControls) -> None:
        self._updating = True
        try:
            self._flipped = c.flipped
            self.axis_buttons[c.axis].setChecked(True)
            k = "xyz".index(c.axis)
            lo, hi = self._bounds[0][k], self._bounds[1][k]
            margin = (hi - lo) * 0.02
            self.position.setRange(lo - margin, hi + margin)
            self.position.setValue(c.position)
            self.slider.setValue(int(round((c.position - lo) / max(hi - lo, 1e-9) * SLIDER_STEPS)))
            self.tilt_a.setValue(c.tilt_a)
            self.tilt_b.setValue(c.tilt_b)
            names = {"z": ("em X", "em Y"), "x": ("em Y", "em Z"), "y": ("em Z", "em X")}[c.axis]
            self.tilt_a.setToolTip(f"Girar o plano {names[0]}")
            self.tilt_b.setToolTip(f"Girar o plano {names[1]}")
        finally:
            self._updating = False

    def set_from_plane(self, plane: CutPlane) -> None:
        """Atualiza os controles a partir do plano arrastado no 3D."""
        current = self.controls().axis
        self.set_controls(controls_from_plane(self._bounds, plane, prefer_axis=current))
        self._emit(update_widget=False)

    def set_info(self, html: str) -> None:
        self.info.setText(html)

    # ---------------------------------------------------------- eventos
    def _set_axis(self, axis: str) -> None:
        k = "xyz".index(axis)
        center = float(self._bounds.mean(axis=0)[k])
        self.set_controls(PlaneControls(axis, center, 0.0, 0.0, False))
        self._emit()

    def _slider_moved(self, value: int) -> None:
        if self._updating:
            return
        k = "xyz".index(self.controls().axis)
        lo, hi = self._bounds[0][k], self._bounds[1][k]
        self._updating = True
        self.position.setValue(lo + (hi - lo) * value / SLIDER_STEPS)
        self._updating = False
        self._emit()

    def _controls_changed(self, *_):
        if self._updating:
            return
        c = self.controls()
        self.set_controls(c)  # sincroniza o slider
        self._emit()

    def _flip(self):
        c = self.controls()
        c.flipped = not c.flipped
        self.set_controls(c)
        self._emit()

    def _reset(self):
        self._set_axis(self.controls().axis)

    def _emit(self, update_widget: bool = True):
        plane = self.plane()
        pos, neg = side_names(plane)
        self.flip.setText(f"Inverter lado (destaque: {pos})")
        self.plane_changed.emit((plane, update_widget))
