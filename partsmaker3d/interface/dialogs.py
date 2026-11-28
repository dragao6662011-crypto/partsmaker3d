"""Diálogos: assistente de importação, resultado de correção, tamanho, exportação."""
from __future__ import annotations

import os

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton,
    QSpinBox, QTextBrowser, QVBoxLayout, QWidget,
)

from .. import APP_NAME, __version__
from ..core.mesh_export import EXPORT_FORMATS, ExportCheck
from ..core.mesh_import import SUPPORTED_FORMATS, ImportResult
from ..core.mesh_repair import RepairOptions, RepairResult
from ..core.mesh_validation import MeshReport, total_problems
from ..core.units import Unit, format_dims
from ..project.operations import ImportOptions
from . import theme
from .panels import report_html


def _headline(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Headline")
    lab.setWordWrap(True)
    return lab


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Hint")
    lab.setWordWrap(True)
    return lab


class RepairOptionsBox(QGroupBox):
    def __init__(self, parent=None):
        super().__init__("Opções avançadas de correção", parent)
        self.setCheckable(True)
        self.setChecked(False)
        lay = QVBoxLayout(self)
        o = RepairOptions()
        self.merge = QCheckBox("Unir vértices coincidentes (não muda a forma)")
        self.merge.setChecked(o.merge_vertices)
        self.degenerate = QCheckBox("Remover faces degeneradas (sem área)")
        self.degenerate.setChecked(o.remove_degenerate)
        self.duplicates = QCheckBox("Remover faces duplicadas")
        self.duplicates.setChecked(o.remove_duplicates)
        self.normals = QCheckBox("Corrigir normais (orientação das faces)")
        self.normals.setChecked(o.fix_normals)
        self.holes = QCheckBox("Fechar buracos de até")
        self.holes.setChecked(o.fill_holes)
        self.hole_size = QSpinBox()
        self.hole_size.setRange(3, 100000)
        self.hole_size.setValue(o.max_hole_edges)
        self.hole_size.setSuffix(" arestas")
        row = QHBoxLayout()
        row.addWidget(self.holes)
        row.addWidget(self.hole_size)
        row.addStretch()
        self.fragments = QCheckBox("Remover fragmentos soltos minúsculos (sujeira de modelos de IA)")
        self.fragments.setChecked(o.remove_small_fragments)
        for w in (self.merge, self.degenerate, self.duplicates, self.normals):
            lay.addWidget(w)
        lay.addLayout(row)
        lay.addWidget(self.fragments)
        self.toggled.connect(self._toggle)
        self._toggle(False)

    def _toggle(self, on):
        for w in self.findChildren(QWidget):
            w.setVisible(on)
        self.setMaximumHeight(16777215 if on else 26)

    def options(self) -> RepairOptions:
        return RepairOptions(
            merge_vertices=self.merge.isChecked(), remove_degenerate=self.degenerate.isChecked(),
            remove_duplicates=self.duplicates.isChecked(), fix_normals=self.normals.isChecked(),
            fill_holes=self.holes.isChecked(), max_hole_edges=self.hole_size.value(),
            remove_small_fragments=self.fragments.isChecked(),
        )


class ImportAssistantDialog(QDialog):
    """Primeira tela depois de ler o arquivo: problemas, unidade, tamanho e orientação."""

    def __init__(self, result: ImportResult, reports: list[MeshReport], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Assistente de importação")
        self.setMinimumWidth(620)
        self.result = result
        self.reports = reports
        lay = QVBoxLayout(self)
        n = total_problems(reports)
        fragments = sum(r.small_fragments for r in reports)
        name = os.path.basename(result.path)
        if n:
            lay.addWidget(_headline(f"Encontramos {n} problema(s) em “{name}”. Corrigir automaticamente?"))
            lay.addWidget(_hint("A correção é feita numa cópia. O arquivo original fica guardado no "
                                "projeto e você pode desfazer a qualquer momento (Ctrl+Z)."))
        else:
            lay.addWidget(_headline(f"“{name}” está em bom estado."))
            lay.addWidget(_hint("Nenhum problema de malha que impeça a impressão foi encontrado."))

        info = QLabel(
            f"<b>Formato:</b> {SUPPORTED_FORMATS[result.format]} &nbsp; "
            f"<b>Malhas:</b> {len(result.meshes)} &nbsp; "
            f"<b>Faces:</b> {result.face_count:,}".replace(",", ".")
        )
        lay.addWidget(info)

        details = QTextBrowser()
        details.setHtml(report_html(reports))
        details.setMinimumHeight(150)
        lay.addWidget(details, 1)

        self.repair = QCheckBox("Corrigir problemas automaticamente (recomendado)")
        self.repair.setChecked(n > 0)
        self.repair.setEnabled(n > 0 or fragments > 0)
        lay.addWidget(self.repair)
        self.repair_box = RepairOptionsBox()
        if fragments:
            self.repair_box.fragments.setChecked(False)
        lay.addWidget(self.repair_box)

        # ---- tamanho e unidade
        size = QGroupBox("Tamanho")
        form = QFormLayout(size)
        ext = result.extents
        self.unit = QComboBox()
        for u in Unit:
            self.unit.addItem(u.label, u)
        self.unit.currentIndexChanged.connect(self._update_size_preview)
        form.addRow("Unidade do arquivo:", self.unit)
        self.resize_box = QCheckBox("Ajustar a altura para")
        # sugestão visível (o usuário confirma ao clicar em Importar): modelo minúsculo, típico de IA
        self.resize_box.setChecked(bool(result.scale_hint) and float(max(ext)) < 10.0)
        self.height = QDoubleSpinBox()
        self.height.setRange(0.1, 5000)
        self.height.setDecimals(1)
        self.height.setValue(100.0)
        self.height.setSuffix(" mm")
        self.height.valueChanged.connect(self._update_size_preview)
        self.resize_box.toggled.connect(self._update_size_preview)
        row = QHBoxLayout()
        row.addWidget(self.resize_box)
        row.addWidget(self.height)
        row.addWidget(_hint("(proporção mantida)"))
        row.addStretch()
        form.addRow("", self._wrap(row))
        self.size_preview = QLabel()
        form.addRow("Tamanho final:", self.size_preview)
        if result.scale_hint:
            warn = QLabel(f"<span style='color:{theme.WARN}'>⚠ {result.scale_hint}</span>")
            warn.setWordWrap(True)
            form.addRow(warn)
        lay.addWidget(size)

        # ---- orientação
        orient = QGroupBox("Orientação")
        ol = QVBoxLayout(orient)
        self.y_up = QCheckBox("Deixar em pé: converter Y para cima → Z para cima")
        self.y_up.setChecked(result.up_axis_guess == "Y")
        self.y_up.toggled.connect(self._update_size_preview)
        ol.addWidget(self.y_up)
        ol.addWidget(_hint(result.up_axis_reason))
        lay.addWidget(orient)

        buttons = QDialogButtonBox()
        ok = buttons.addButton("Importar", QDialogButtonBox.AcceptRole)
        ok.setObjectName("Primary")
        buttons.addButton("Cancelar", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self._ext = ext
        self._update_size_preview()

    @staticmethod
    def _wrap(layout) -> QWidget:
        w = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    def _final_extents(self) -> np.ndarray:
        ext = np.array(self._ext, dtype=float)
        if self.y_up.isChecked():
            ext = np.array([ext[0], ext[2], ext[1]])
        if self.resize_box.isChecked():
            return ext * (self.height.value() / ext[2]) if ext[2] > 0 else ext
        return ext * Unit.parse(self.unit.currentData()).to_mm

    def _update_size_preview(self, *_):
        self.unit.setEnabled(not self.resize_box.isChecked())
        self.size_preview.setText(f"<b>{format_dims(self._final_extents(), Unit.MM)}</b> (L × P × A)")

    def options(self) -> ImportOptions:
        return ImportOptions(
            file_unit=Unit.parse(self.unit.currentData()),
            target_height_mm=self.height.value() if self.resize_box.isChecked() else None,
            y_up_to_z_up=self.y_up.isChecked(),
            repair=self.repair.isChecked(),
            repair_options=self.repair_box.options(),
        )


class RepairResultDialog(QDialog):
    """Relatório antes/depois da correção."""

    def __init__(self, results: list[RepairResult], parent=None, title="Resultado da correção"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(640, 460)
        lay = QVBoxLayout(self)
        ok_all = all(r.after.printable for r in results)
        changed = [r for r in results if r.changed]
        if not changed and ok_all:
            lay.addWidget(_headline("Nada precisou ser corrigido."))
        elif not changed:
            lay.addWidget(_headline("Não foi possível corrigir automaticamente o que resta. Veja abaixo."))
        elif ok_all:
            lay.addWidget(_headline("Pronto! A malha foi corrigida e está pronta para impressão."))
        else:
            lay.addWidget(_headline("Parte dos problemas foi corrigida. Veja o que ainda resta."))
        cols = QHBoxLayout()
        for label, reps in (("Antes", [r.before for r in results]), ("Depois", [r.after for r in results])):
            box = QVBoxLayout()
            box.addWidget(QLabel(f"<b>{label}</b>"))
            tb = QTextBrowser()
            tb.setHtml(report_html(reps))
            box.addWidget(tb)
            cols.addLayout(box)
        lay.addLayout(cols, 1)
        actions = [a for r in results for a in r.actions]
        if actions:
            lay.addWidget(QLabel("<b>O que foi feito:</b>"))
            lay.addWidget(_hint("• " + "<br>• ".join(actions)))
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class SizeDialog(QDialog):
    """Escala uniforme: definir altura, fator ou converter unidade."""

    def __init__(self, extents_mm, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Definir tamanho")
        self.setMinimumWidth(440)
        self.ext = np.asarray(extents_mm, float)
        lay = QVBoxLayout(self)
        lay.addWidget(_hint(f"Tamanho atual: <b>{format_dims(self.ext, Unit.MM)}</b>. "
                            "A proporção do objeto é sempre mantida."))
        self.group = QButtonGroup(self)
        form = QFormLayout()
        self.r_height = QRadioButton("Altura final:")
        self.height = QDoubleSpinBox()
        self.height.setRange(0.1, 5000)
        self.height.setDecimals(2)
        self.height.setSuffix(" mm")
        self.height.setValue(float(self.ext[2]) if self.ext[2] > 0 else 100)
        self.r_factor = QRadioButton("Multiplicar por:")
        self.factor = QDoubleSpinBox()
        self.factor.setRange(0.0001, 10000)
        self.factor.setDecimals(4)
        self.factor.setValue(1.0)
        self.r_unit = QRadioButton("O modelo estava em:")
        self.unit = QComboBox()
        self.unit.addItem("Centímetros (×10)", Unit.CM)
        self.unit.addItem("Metros (×1000)", Unit.M)
        for r, w in ((self.r_height, self.height), (self.r_factor, self.factor), (self.r_unit, self.unit)):
            self.group.addButton(r)
            form.addRow(r, w)
            w.installEventFilter(self)
        self.r_height.setChecked(True)
        lay.addLayout(form)
        self.preview = QLabel()
        lay.addWidget(self.preview)
        for sig in (self.height.valueChanged, self.factor.valueChanged, self.unit.currentIndexChanged,
                    self.group.buttonToggled):
            sig.connect(self._update)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Aplicar")
        bb.button(QDialogButtonBox.Cancel).setText("Cancelar")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._update()

    def eventFilter(self, obj, event):
        if event.type() == event.Type.FocusIn:
            for r, w in ((self.r_height, self.height), (self.r_factor, self.factor), (self.r_unit, self.unit)):
                if w is obj:
                    r.setChecked(True)
        return False

    def factor_value(self) -> float:
        if self.r_height.isChecked():
            return self.height.value() / self.ext[2] if self.ext[2] > 0 else 1.0
        if self.r_factor.isChecked():
            return self.factor.value()
        return Unit.parse(self.unit.currentData()).to_mm

    def _update(self, *_):
        self.preview.setText(f"Resultado: <b>{format_dims(self.ext * self.factor_value(), Unit.MM)}</b>")


class ExportDialog(QDialog):
    def __init__(self, project_name: str, has_selection: bool, checks: list[ExportCheck],
                 default_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Exportar para impressão")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        bad = [c for c in checks if not c.ok]
        if bad:
            lay.addWidget(_headline(f"{len(bad)} peça(s) podem dar problema no fatiador."))
            lay.addWidget(_hint("<br>".join(c.message() for c in bad)))
            self.fix = QCheckBox("Corrigir automaticamente antes de exportar (recomendado)")
            self.fix.setChecked(True)
            lay.addWidget(self.fix)
        else:
            lay.addWidget(_headline("Checagem final: todas as peças estão prontas para o fatiador."))
            self.fix = None
        form = QFormLayout()
        self.name = QLineEdit(project_name)
        form.addRow("Nome do projeto:", self.name)
        dir_row = QHBoxLayout()
        self.folder = QLineEdit(default_dir)
        browse = QPushButton("Escolher…")
        browse.clicked.connect(self._browse)
        dir_row.addWidget(self.folder, 1)
        dir_row.addWidget(browse)
        form.addRow("Salvar em:", ImportAssistantDialog._wrap(dir_row))
        self.fmt = QComboBox()
        for k, v in EXPORT_FORMATS.items():
            self.fmt.addItem(v, k)
        form.addRow("Formato:", self.fmt)
        self.mode = QComboBox()
        self.mode.addItem("Todas as peças, um arquivo por peça (recomendado)", "separate")
        if has_selection:
            self.mode.addItem("Somente as peças selecionadas", "selected")
        self.mode.addItem("Todas as peças num único arquivo", "single")
        form.addRow("O que exportar:", self.mode)
        self.only_visible = QCheckBox("Ignorar peças ocultas")
        self.only_visible.setChecked(True)
        form.addRow("", self.only_visible)
        lay.addLayout(form)
        lay.addWidget(_hint("Será criada a pasta <i>Nome/Pecas</i> com os arquivos em milímetros, "
                            "mais <i>Original/</i> e <i>Projeto/projeto_parts.json</i>."))
        bb = QDialogButtonBox()
        ok = bb.addButton("Exportar", QDialogButtonBox.AcceptRole)
        ok.setObjectName("Primary")
        bb.addButton("Cancelar", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Pasta de destino", self.folder.text())
        if d:
            self.folder.setText(d)


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Sobre o {APP_NAME}")
        lay = QVBoxLayout(self)
        lay.addWidget(_headline(f"{APP_NAME} {__version__}"))
        lay.addWidget(_hint(
            "Separação, preparação e montagem de modelos 3D para impressão.<br><br>"
            "Etapa 1 (Fundação): importação, visualização, análise e correção de malha, "
            "dimensões e escala, projetos e exportação.<br>"
            "Etapa 2 (Cortes): corte por plano nos três eixos e inclinado, com tampas "
            "fechadas e verificação das peças.<br>"
            "Etapa 3 (Encaixes): análise da superfície de contato, sugestão automática, "
            "perfis de tolerância por material, validação e vistas explodida e em corte.<br>"
            "Etapa 4 (Separar em partes): identificação automática do personagem pintando cada parte, "
            "pincéis para corrigir e corte só dentro de cada ligação.<br><br>"
            "Bibliotecas: PySide6 (LGPL-3.0), VTK e PyVista (BSD-3/MIT), trimesh (MIT), "
            "NumPy e SciPy (BSD-3), NetworkX (BSD-3), lxml (BSD-3), Manifold3D (Apache-2.0)."
        ))
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


def separator() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setStyleSheet(f"color: {theme.BORDER}")
    return f


class ProfilesDialog(QDialog):
    """Editar perfis de tolerância e gerar a peça de calibração."""

    COLS = [("name", "Nome"), ("slide_clearance", "Deslizante"), ("press_clearance", "Pressão"),
            ("depth_clearance", "Fundo"), ("min_wall", "Parede mín."), ("flexible", "Flexível")]

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QHeaderView, QTableWidget
        from ..connectors.tolerance import load_profiles
        self.setWindowTitle("Perfis de tolerância")
        self.resize(640, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(_headline("Perfis de tolerância (folgas em mm, por lado)"))
        lay.addWidget(_hint(
            "Os valores de fábrica são um ponto de partida. Para acertar na sua impressora, gere a peça de "
            "calibração, imprima, veja qual furo encaixa como você quer e salve um perfil seu com essa folga."))
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([c[1] for c in self.COLS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("+ Novo perfil")
        add.clicked.connect(self.add_profile)
        rem = QPushButton("− Remover")
        rem.clicked.connect(self.remove_profile)
        calib = QPushButton(theme.icon("export"), "Gerar peça de calibração…")
        calib.clicked.connect(self.export_calibration)
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch(1)
        row.addWidget(calib)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Salvar")
        bb.button(QDialogButtonBox.Cancel).setText("Cancelar")
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        for p in load_profiles():
            self._add_row(p)

    def _add_row(self, p):
        from PySide6.QtWidgets import QTableWidgetItem
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, (key, _label) in enumerate(self.COLS):
            val = getattr(p, key)
            if key == "flexible":
                it = QTableWidgetItem("")
                it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                it.setCheckState(Qt.Checked if val else Qt.Unchecked)
            else:
                it = QTableWidgetItem(val if isinstance(val, str) else f"{val:.2f}")
            if p.builtin and key == "name":
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                it.setToolTip("Perfil de fábrica: os valores podem ser ajustados, o nome não.")
            it.setData(Qt.UserRole, p.builtin)
            self.table.setItem(r, c, it)

    def add_profile(self):
        from ..connectors.tolerance import ToleranceProfile
        names = {self.table.item(r, 0).text() for r in range(self.table.rowCount())}
        n = 1
        while f"Meu perfil {n}" in names:
            n += 1
        self._add_row(ToleranceProfile(f"Meu perfil {n}", "PLA", 0.15, 0.05, 0.30, 1.2))
        self.table.setCurrentCell(self.table.rowCount() - 1, 0)

    def remove_profile(self):
        r = self.table.currentRow()
        if r < 0:
            return
        if self.table.item(r, 0).data(Qt.UserRole):
            QMessageBox.information(self, "Perfis", "Perfis de fábrica não podem ser removidos.")
            return
        self.table.removeRow(r)

    def profiles(self):
        from ..connectors.tolerance import BUILTIN, ToleranceProfile
        builtin = {p.name for p in BUILTIN}
        out = []
        for r in range(self.table.rowCount()):
            def num(c, lo=0.0, hi=5.0, r=r):
                try:
                    v = float(self.table.item(r, c).text().replace(",", "."))
                except (ValueError, AttributeError):
                    v = 0.15  # célula vazia ou texto inválido
                return min(max(v, lo), hi) if v == v else lo
            name = self.table.item(r, 0).text().strip() or f"Perfil {r + 1}"
            out.append(ToleranceProfile(
                name, name, num(1, 0, 1), num(2, 0, 1), num(3, 0, 2), num(4, 0.4, 5),
                flexible=self.table.item(r, 5).checkState() == Qt.Checked, builtin=name in builtin))
        return out

    def save(self):
        from ..connectors.tolerance import save_user_profiles
        save_user_profiles(self.profiles())
        self.accept()

    def export_calibration(self, folder: str | None = None):
        from ..connectors.calibration import calibration_pins, calibration_plate
        if not folder:
            folder = QFileDialog.getExistingDirectory(self, "Pasta para a peça de calibração")
        if not folder:
            return None
        paths = []
        for name, mesh in (("calibracao_furos.stl", calibration_plate()), ("calibracao_pinos.stl", calibration_pins())):
            path = os.path.join(folder, name)
            mesh.export(path)
            paths.append(path)
        if self.isVisible():
            QMessageBox.information(
                self, "Peça de calibração",
                "Arquivos salvos:\n" + "\n".join(paths) +
                "\n\nImprima as duas peças. Cada furo tem pontinhos embaixo: 1 ponto = 0,05 mm de folga, "
                "2 pontos = 0,10 mm … 8 pontos = 0,40 mm. O primeiro furo em que o pino entra e sai com a mão "
                "é a sua folga deslizante; o anterior (entra apertado) é a de pressão.")
        return paths
