"""Painéis laterais: ferramentas (esquerda), peças/propriedades/malha/histórico (direita)."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QFormLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QTabWidget, QTextBrowser, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..core.mesh_validation import ERROR, INFO, WARNING, MeshReport
from ..core.units import Unit, format_dims_compact as format_dims, format_length
from . import theme


def section(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName("SectionTitle")
    return lab


class ToolsPanel(QWidget):
    """Barra lateral esquerda. Cada botão está ligado a uma ação real (QAction);
    as ferramentas de etapas futuras aparecem desativadas, com a etapa no tooltip."""

    def __init__(self, groups, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("Panel")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 4, 8, 8)
        lay.setSpacing(4)
        self.buttons: dict[str, QPushButton] = {}
        for title, actions in groups:
            lay.addWidget(section(title))
            for action in actions:
                btn = QPushButton(action.icon(), action.text().replace("&", ""))
                btn.setObjectName("Tool")
                btn.setToolTip(action.toolTip())
                btn.setEnabled(action.isEnabled())
                btn.setCheckable(action.isCheckable())
                btn.setChecked(action.isChecked())
                btn.clicked.connect(action.trigger)
                action.changed.connect(lambda b=btn, a=action: (b.setEnabled(a.isEnabled()),
                                                                 b.setChecked(a.isChecked()),
                                                                 b.setToolTip(a.toolTip())))
                lay.addWidget(btn)
                self.buttons[action.objectName() or action.text()] = btn
        lay.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)


def color_icon(rgb) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(QColor.fromRgbF(*rgb))
    return QIcon(pm)


class PartsPanel(QWidget):
    selection_changed = Signal(list)
    visibility_toggled = Signal(str, bool)
    renamed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Peça", "Dimensões"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.tree.setColumnWidth(0, 150)
        self.tree.header().setStretchLastSection(True)
        self.tree.setToolTip("Marque/desmarque para mostrar ou ocultar. Clique duplo (ou F2) para renomear.")
        self.tree.itemSelectionChanged.connect(self._emit_selection)
        self.tree.itemChanged.connect(self._item_changed)
        lay.addWidget(self.tree, 2)

        lay.addWidget(section("Propriedades"))
        props = QWidget()
        self.form = QFormLayout(props)
        self.form.setContentsMargins(2, 0, 2, 0)
        self.form.setLabelAlignment(Qt.AlignRight)
        self._fields: dict[str, QLabel] = {}
        for key, label in [("name", "Nome"), ("dims", "Dimensões"), ("x", "Largura (X)"),
                           ("y", "Profundidade (Y)"), ("z", "Altura (Z)"), ("volume", "Volume"),
                           ("area", "Área"), ("faces", "Faces"), ("vertices", "Vértices"),
                           ("status", "Estado"), ("source", "Origem")]:
            val = QLabel("—")
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            val.setWordWrap(True)
            self._fields[key] = val
            self.form.addRow(label + ":", val)
        lay.addWidget(props, 0)
        self._updating = False

    def set_parts(self, parts, selected_ids, unit: Unit) -> None:
        self._updating = True
        self.tree.blockSignals(True)
        self.tree.clear()
        for p in parts:
            item = QTreeWidgetItem([p.name, format_dims(p.extents, unit)])
            item.setData(0, Qt.UserRole, p.id)
            item.setIcon(0, color_icon(p.color))
            item.setFlags(item.flags() | Qt.ItemIsEditable | Qt.ItemIsUserCheckable)
            item.setCheckState(0, Qt.Checked if p.visible else Qt.Unchecked)
            if not p.visible:
                item.setForeground(0, QBrush(QColor(theme.TEXT_DIM)))
            self.tree.addTopLevelItem(item)
            if p.id in selected_ids:
                item.setSelected(True)
        self.tree.blockSignals(False)
        self._updating = False

    def selected_ids(self) -> list[str]:
        return [it.data(0, Qt.UserRole) for it in self.tree.selectedItems()]

    def select_ids(self, ids) -> None:
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            it.setSelected(it.data(0, Qt.UserRole) in ids)
        self.tree.blockSignals(False)

    def edit_selected(self) -> None:
        items = self.tree.selectedItems()
        if items:
            self.tree.editItem(items[0], 0)

    def _emit_selection(self):
        if not self._updating:
            self.selection_changed.emit(self.selected_ids())

    def _item_changed(self, item, column):
        if self._updating or column != 0:
            return
        pid = item.data(0, Qt.UserRole)
        self.visibility_toggled.emit(pid, item.checkState(0) == Qt.Checked)
        self.renamed.emit(pid, item.text(0))

    def show_properties(self, part, report: MeshReport | None, unit: Unit) -> None:
        f = self._fields
        if part is None:
            for v in f.values():
                v.setText("—")
            return
        e = part.extents
        f["name"].setText(part.name)
        f["dims"].setText(format_dims(e, unit))
        f["x"].setText(format_length(e[0], unit))
        f["y"].setText(format_length(e[1], unit))
        f["z"].setText(format_length(e[2], unit))
        f["faces"].setText(f"{len(part.mesh.faces):,}".replace(",", "."))
        f["vertices"].setText(f"{len(part.mesh.vertices):,}".replace(",", "."))
        f["source"].setText(part.source)
        if report is not None:
            if report.volume is not None:
                vol_cm3 = report.volume / 1000.0
                f["volume"].setText(f"{vol_cm3:,.2f} cm³".replace(",", "X").replace(".", ",").replace("X", "."))
            else:
                f["volume"].setText("indefinido (malha aberta)")
            f["area"].setText(f"{report.area / 100.0:,.2f} cm²".replace(",", "X").replace(".", ",").replace("X", "."))
            color = theme.OK if report.printable and not report.problems else theme.WARN if report.printable else theme.ERR
            f["status"].setText(f"<span style='color:{color}'>● {report.status_text}</span>")
        else:
            for k in ("volume", "area", "status"):
                f[k].setText("—")


SEVERITY_STYLE = {
    ERROR: (theme.ERR, "Problema"),
    WARNING: (theme.WARN, "Aviso"),
    INFO: (theme.TEXT_DIM, "Informação"),
}


def report_html(reports: list[MeshReport], heading: str | None = None) -> str:
    parts = []
    if heading:
        parts.append(f"<h3 style='margin:4px 0'>{html.escape(heading)}</h3>")
    for r in reports:
        color = theme.OK if r.printable and not r.problems else theme.WARN if r.printable else theme.ERR
        parts.append(
            f"<p style='margin:8px 0 2px 0'><b>{html.escape(r.name or 'Peça')}</b> "
            f"<span style='color:{color}'>● {r.status_text}</span><br>"
            f"<span style='color:{theme.TEXT_DIM}'>{r.faces:,} faces · {r.vertices:,} vértices"
            f"</span></p>".replace(",", ".")
        )
        if not r.issues:
            parts.append(f"<p style='color:{theme.OK};margin:0 0 0 12px'>Nenhum problema encontrado.</p>")
        for i in r.issues:
            c, _ = SEVERITY_STYLE[i.severity]
            parts.append(
                f"<p style='margin:2px 0 2px 12px'><span style='color:{c}'>●</span> "
                f"<b>{html.escape(i.title)}</b><br><span style='color:{theme.TEXT_DIM}'>"
                f"{html.escape(i.detail)}</span></p>"
            )
    return "".join(parts)


class ReportPanel(QWidget):
    def __init__(self, analyze_action=None, repair_action=None, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(False)
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        for act in (analyze_action, repair_action):
            if act is not None:
                b = QPushButton(act.icon(), act.text().replace("&", ""))
                b.clicked.connect(act.trigger)
                act.changed.connect(lambda b=b, a=act: b.setEnabled(a.isEnabled()))
                b.setEnabled(act.isEnabled())
                row.addWidget(b)
        lay.addLayout(row)
        self.set_reports([])

    def set_reports(self, reports: list[MeshReport]) -> None:
        if not reports:
            self.view.setHtml(f"<p style='color:{theme.TEXT_DIM}'>Importe um modelo para ver a análise da malha.</p>")
        else:
            self.view.setHtml(report_html(reports))


class HistoryPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.NoSelection)
        lay.addWidget(self.list)
        hint = QLabel("Ctrl+Z desfaz e Ctrl+Y refaz. Itens em cinza foram desfeitos.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

    def set_history(self, labels) -> None:
        self.list.clear()
        for label, active in labels:
            it = QListWidgetItem(("✓ " if active else "↶ ") + label)
            if not active:
                it.setForeground(QBrush(QColor(theme.TEXT_DIM)))
            self.list.addItem(it)
        self.list.scrollToBottom()


class RightPanel(QTabWidget):
    def __init__(self, parts: PartsPanel, report: ReportPanel, history: HistoryPanel, parent=None):
        super().__init__(parent)
        self.addTab(parts, "Peças")
        self.addTab(report, "Malha")
        self.addTab(history, "Histórico")
