"""Painel do Modo Funko: revisar, ajustar e aprovar os cortes sugeridos."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)

from ..funko.auto_cuts import COLORS, FunkoPlan
from . import theme

SLIDER_STEPS = 1000
AXIS_NAMES = {"z": "altura (Z)", "x": "lateral (X)", "y": "frente/trás (Y)"}


def _swatch(rgb) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(QColor.fromRgbF(*rgb))
    return QIcon(pm)


class FunkoPanel(QWidget):
    changed = Signal()  # algum corte mudou (posição, inclinação, ligado/desligado)
    selected = Signal(str)
    confirmed = Signal()
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self.plan: FunkoPlan | None = None
        self._bounds = np.array([[0, 0, 0], [1, 1, 1]], float)
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        self.title = QLabel("Modo Funko")
        self.title.setObjectName("Headline")
        self.title.setWordWrap(True)
        lay.addWidget(self.title)
        hint = QLabel("O programa sugeriu onde separar o personagem. Marque ou desmarque cada corte, "
                      "clique num deles para ajustar a posição e a inclinação, e aprove. "
                      "Nada é cortado antes de clicar em Separar peças.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.list = QListWidget()
        self.list.setMaximumHeight(150)
        self.list.currentRowChanged.connect(self._row_changed)
        self.list.itemChanged.connect(self._item_toggled)
        lay.addWidget(self.list)
        self.reason = QLabel()
        self.reason.setObjectName("Hint")
        self.reason.setWordWrap(True)
        lay.addWidget(self.reason)

        self.form_box = QWidget()
        form = QFormLayout(self.form_box)
        form.setContentsMargins(0, 0, 0, 0)
        form.setLabelAlignment(Qt.AlignRight)
        pos_row = QHBoxLayout()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, SLIDER_STEPS)
        self.slider.valueChanged.connect(self._slider_moved)
        self.position = QDoubleSpinBox()
        self.position.setDecimals(1)
        self.position.setSuffix(" mm")
        self.position.setSingleStep(0.5)
        self.position.setKeyboardTracking(False)
        self.position.valueChanged.connect(self._edited)
        pos_row.addWidget(self.slider, 1)
        pos_row.addWidget(self.position)
        w = QWidget()
        w.setLayout(pos_row)
        pos_row.setContentsMargins(0, 0, 0, 0)
        self.axis_label = QLabel()
        form.addRow("Direção:", self.axis_label)
        form.addRow("Posição:", w)
        self.tilt_a = self._angle()
        self.tilt_b = self._angle()
        form.addRow("Inclinação 1:", self.tilt_a)
        form.addRow("Inclinação 2:", self.tilt_b)
        lay.addWidget(self.form_box)

        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.notes.setTextFormat(Qt.RichText)
        lay.addWidget(self.notes)
        self.then_connectors = QCheckBox("Depois de separar, abrir a tela de encaixes")
        self.then_connectors.setChecked(True)
        lay.addWidget(self.then_connectors)

        row = QHBoxLayout()
        self.ok_btn = QPushButton(theme.icon("funko"), "Separar peças")
        self.ok_btn.setObjectName("Primary")
        self.ok_btn.setShortcut("Return")
        self.ok_btn.clicked.connect(self.confirmed)
        cancel = QPushButton("Cancelar")
        cancel.setShortcut("Esc")
        cancel.clicked.connect(self.cancelled)
        row.addWidget(self.ok_btn, 1)
        row.addWidget(cancel)
        lay.addLayout(row)
        lay.addStretch(1)

    def _angle(self):
        s = QDoubleSpinBox()
        s.setRange(-60, 60)
        s.setDecimals(0)
        s.setSuffix("°")
        s.setKeyboardTracking(False)
        s.valueChanged.connect(self._edited)
        return s

    # -------------------------------------------------------------- dados
    def set_plan(self, name: str, plan: FunkoPlan, bounds):
        self.plan = plan
        self._bounds = np.asarray(bounds, float)
        self.title.setText(f"Modo Funko: {name}")
        self._loading = True
        self.list.clear()
        for c in plan.cuts:
            it = QListWidgetItem(_swatch(COLORS[c.key]), c.label)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if c.enabled else Qt.Unchecked)
            it.setToolTip(c.reason)
            it.setData(Qt.UserRole, c.key)
            self.list.addItem(it)
        self._loading = False
        notes = "".join(f"<br><span style='color:{theme.WARN}'>⚠ {n}</span>" for n in plan.notes)
        self.notes.setText(notes[4:] if notes else "")
        if not plan.cuts:
            self.reason.setText("Nenhum corte foi sugerido para este modelo.")
        self.list.setCurrentRow(0 if plan.cuts else -1)
        self._row_changed(self.list.currentRow())
        self._update_ok()

    def current(self):
        row = self.list.currentRow()
        if self.plan is None or not (0 <= row < len(self.plan.cuts)):
            return None
        return self.plan.cuts[row]

    def _row_changed(self, row):
        c = self.current()
        self.form_box.setVisible(bool(c and c.controls))
        if c is None:
            return
        self.reason.setText(c.reason)
        if c.controls is not None:
            self._loading = True
            k = "xyz".index(c.controls.axis)
            lo, hi = self._bounds[0][k], self._bounds[1][k]
            self.axis_label.setText(AXIS_NAMES[c.controls.axis])
            self.position.setRange(lo, hi)
            self.position.setValue(c.controls.position)
            self.slider.setValue(int(round((c.controls.position - lo) / max(hi - lo, 1e-9) * SLIDER_STEPS)))
            self.tilt_a.setValue(c.controls.tilt_a)
            self.tilt_b.setValue(c.controls.tilt_b)
            self._loading = False
        self.selected.emit(c.key)

    def _slider_moved(self, v):
        if self._loading:
            return
        c = self.current()
        if c is None or c.controls is None:
            return
        k = "xyz".index(c.controls.axis)
        lo, hi = self._bounds[0][k], self._bounds[1][k]
        self.position.setValue(lo + (hi - lo) * v / SLIDER_STEPS)

    def _edited(self, *_):
        if self._loading:
            return
        c = self.current()
        if c is None or c.controls is None:
            return
        c.controls.position = float(self.position.value())
        c.controls.tilt_a = float(self.tilt_a.value())
        c.controls.tilt_b = float(self.tilt_b.value())
        k = "xyz".index(c.controls.axis)
        lo, hi = self._bounds[0][k], self._bounds[1][k]
        self._loading = True
        self.slider.setValue(int(round((c.controls.position - lo) / max(hi - lo, 1e-9) * SLIDER_STEPS)))
        self._loading = False
        self.changed.emit()

    def _item_toggled(self, item):
        if self._loading or self.plan is None:
            return
        row = self.list.row(item)
        self.plan.cuts[row].enabled = item.checkState() == Qt.Checked
        self._update_ok()
        self.changed.emit()

    def _update_ok(self):
        self.ok_btn.setEnabled(bool(self.plan and any(c.enabled for c in self.plan.cuts)))
