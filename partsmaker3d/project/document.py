"""Documento aberto: peças, original, unidades, histórico e log de operações."""
from __future__ import annotations

from datetime import datetime

from .. import __version__
from ..core.part import DocState, OriginalModel, Part, palette_color
from ..core.units import DEFAULT_UNIT, Unit
from .history_manager import HistoryManager

DEFAULT_TOLERANCES = {
    # Pontos de partida para a Etapa 3 (encaixes). Calibráveis pelo usuário.
    "perfil_ativo": "PLA",
    "perfis": {
        "PLA": {"folga_radial_mm": 0.20, "folga_profundidade_mm": 0.30},
        "PETG": {"folga_radial_mm": 0.25, "folga_profundidade_mm": 0.35},
    },
}


class Document:
    def __init__(self, name: str = "Sem título"):
        self.name = name
        self.path: str | None = None  # caminho do .pm3d
        self.original = OriginalModel()
        self.original_parts: tuple[Part, ...] = ()  # como foi lido do arquivo
        self.display_unit: Unit = DEFAULT_UNIT
        self.operations: list[dict] = []
        self.tolerances: dict = {k: (v.copy() if isinstance(v, dict) else v) for k, v in DEFAULT_TOLERANCES.items()}
        self.created = datetime.now().isoformat(timespec="seconds")
        self.dirty = False
        self.history = HistoryManager(DocState())

    # ------------------------------------------------------------------ estado
    @property
    def state(self) -> DocState:
        return self.history.current

    @property
    def parts(self) -> tuple[Part, ...]:
        return self.state.parts

    @property
    def cuts(self) -> list[dict]:
        return list(self.state.cuts)

    def apply(self, label: str, new_state: DocState, details: dict | None = None) -> None:
        """Aplica uma operação registrando-a no histórico."""
        self.history.push(label, new_state)
        self.operations.append({
            "operacao": label,
            "quando": datetime.now().isoformat(timespec="seconds"),
            **(details or {}),
        })
        self.dirty = True

    def undo(self) -> bool:
        if self.history.undo() is None:
            return False
        self.dirty = True
        return True

    def redo(self) -> bool:
        if self.history.redo() is None:
            return False
        self.dirty = True
        return True

    # ------------------------------------------------------------- utilidades
    def next_color(self, offset: int = 0):
        return palette_color(len(self.parts) + offset)

    def manifest(self) -> dict:
        """Metadados do projeto (sem as malhas)."""
        return {
            "aplicativo": "PartsMaker 3D",
            "versao_aplicativo": __version__,
            "formato_projeto": 1,
            "nome": self.name,
            "criado": self.created,
            "modificado": datetime.now().isoformat(timespec="seconds"),
            "unidades": {"interna": "mm", "exibicao": self.display_unit.value,
                         "arquivo_original": self.original.file_unit.value},
            "original": {
                "arquivo": self.original.filename,
                "caminho": self.original.path,
                "formato": self.original.format,
            },
            "pecas": [
                {
                    "id": p.id,
                    "nome": p.name,
                    "cor": list(p.color),
                    "visivel": p.visible,
                    "origem": p.source,
                    "dimensoes_mm": [round(float(x), 4) for x in p.extents],
                    "faces": int(len(p.mesh.faces)),
                    **({"parametros": p.params} if p.params else {}),
                }
                for p in self.parts
            ],
            "cortes": self.cuts,
            "juntas": [dict(j) for j in self.state.joints],
            "encaixes": [{"junta": j["id"], **j["encaixe"]} for j in self.state.joints if j.get("encaixe")],
            "tolerancias": self.tolerances,
            "historico": self.operations,
        }
