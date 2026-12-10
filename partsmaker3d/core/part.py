"""Modelo de dados: peças e estado do documento.

Regra de ouro: uma malha (``trimesh.Trimesh``) guardada numa ``Part`` nunca é
alterada no lugar. Toda operação gera uma malha nova. Isso permite que o
histórico (desfazer/refazer) guarde estados baratos que compartilham as
malhas que não mudaram, e garante que o original nunca é destruído.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace

import numpy as np
import trimesh

from .units import DEFAULT_UNIT, Unit

# Paleta de cores de visualização (agradável em fundo escuro).
PALETTE = [
    (0.80, 0.80, 0.82),
    (0.36, 0.62, 0.95),
    (0.95, 0.60, 0.30),
    (0.45, 0.80, 0.50),
    (0.85, 0.45, 0.70),
    (0.95, 0.85, 0.35),
    (0.45, 0.80, 0.85),
    (0.70, 0.55, 0.95),
    (0.90, 0.40, 0.40),
    (0.60, 0.75, 0.35),
]


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def palette_color(index: int) -> tuple[float, float, float]:
    return PALETTE[index % len(PALETTE)]


@dataclass(frozen=True)
class Part:
    """Uma peça do projeto (uma malha independente)."""

    name: str
    mesh: trimesh.Trimesh
    color: tuple[float, float, float] = PALETTE[0]
    visible: bool = True
    source: str = "importação"
    id: str = field(default_factory=new_id)
    base_mesh: trimesh.Trimesh | None = None  # malha sem encaixes (None = sem encaixes)
    # parâmetros de peças geradas pelo programa (ex.: base/totem), para poder editá-las depois
    params: dict | None = field(default=None, compare=False)
    # malha antes dos furos de pino feitos por uma base (para refazer os furos ao editar a base)
    fit_source: trimesh.Trimesh | None = field(default=None, compare=False)
    # cores do arquivo original (ColorProbe), para separar as partes pelas cores
    colors: object | None = field(default=None, compare=False, repr=False)

    def with_(self, **changes) -> "Part":
        return replace(self, **changes)

    @property
    def extents(self) -> np.ndarray:
        return self.mesh.extents if len(self.mesh.vertices) else np.zeros(3)

    @property
    def bounds(self) -> np.ndarray:
        return self.mesh.bounds if len(self.mesh.vertices) else np.zeros((2, 3))


@dataclass(frozen=True)
class DocState:
    """Estado versionado pelo histórico."""

    parts: tuple[Part, ...] = ()
    cuts: tuple[dict, ...] = ()  # cortes aplicados (entram no desfazer/refazer)
    joints: tuple[dict, ...] = ()  # pares de peças criados por cortes, com seus encaixes

    def with_joints(self, joints) -> "DocState":
        return replace(self, joints=tuple(joints))

    def valid_joints(self) -> list[dict]:
        ids = {p.id for p in self.parts}
        return [j for j in self.joints if j["a"] in ids and j["b"] in ids]

    def with_cuts(self, cuts) -> "DocState":
        return replace(self, cuts=tuple(cuts))

    def with_parts(self, parts) -> "DocState":
        return replace(self, parts=tuple(parts))

    def part(self, part_id: str) -> Part | None:
        for p in self.parts:
            if p.id == part_id:
                return p
        return None

    def replace_part(self, part_id: str, new_part: Part) -> "DocState":
        return self.with_parts(new_part if p.id == part_id else p for p in self.parts)

    def bounds(self, visible_only: bool = False) -> np.ndarray | None:
        parts = [p for p in self.parts if (p.visible or not visible_only) and len(p.mesh.vertices)]
        if not parts:
            return None
        lo = np.min([p.bounds[0] for p in parts], axis=0)
        hi = np.max([p.bounds[1] for p in parts], axis=0)
        return np.array([lo, hi])

    def extents(self) -> np.ndarray:
        b = self.bounds()
        return np.zeros(3) if b is None else b[1] - b[0]


@dataclass
class OriginalModel:
    """Referência ao arquivo original importado (nunca modificado)."""

    path: str | None = None
    filename: str | None = None
    format: str | None = None
    data: bytes | None = None  # bytes do arquivo original, guardados no projeto
    file_unit: Unit = DEFAULT_UNIT  # como o usuário disse que o arquivo deve ser interpretado
