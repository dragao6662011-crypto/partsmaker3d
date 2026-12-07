"""Corte local ("corte plano só dentro da ligação").

Em vez de um plano que atravessa o modelo inteiro (e leva junto o cabelo que desce
pelos ombros), cada ligação é cortada por uma lâmina fina e plana que cobre SÓ a
seção da ligação naquele plano (o pescoço, o ombro, o tornozelo...). O resto do
modelo que cruza o mesmo plano não é tocado.

A lâmina remove uma camada de 0,02 mm (abaixo da resolução de qualquer impressora)
e deixa as duas faces planas, perfeitas para o encaixe.
"""
from __future__ import annotations

from dataclasses import dataclass

import manifold3d as mf
import numpy as np
import trimesh

from ..connectors.shapes import apply, frame_matrix, to_manifold, to_trimesh

GAP = 0.02  # mm removidos pela lâmina
MARGIN = 0.05  # mm: a lâmina passa um pouco da borda da seção para cortar limpo


@dataclass
class Slab:
    origin: np.ndarray
    normal: np.ndarray  # aponta para o lado "a"
    footprint: mf.CrossSection  # no referencial local do plano (z = 0)
    a: object = None  # rótulo/nome do lado + (opcional)
    b: object = None

    @property
    def frame(self) -> np.ndarray:
        return frame_matrix(self.origin, self.normal)

    def to_dict(self) -> dict:
        n = np.asarray(self.normal, float)
        return {"origem": [float(x) for x in self.origin], "normal": [float(x) for x in n / np.linalg.norm(n)]}


def local_section(m: mf.Manifold, origin, normal) -> tuple[mf.CrossSection, np.ndarray]:
    """Seção do sólido no plano, no referencial local do plano."""
    frame = frame_matrix(origin, normal)
    return apply(m, np.linalg.inv(frame)).slice(0.0), frame


def section_regions(cs: mf.CrossSection, min_area: float = 0.05) -> list[mf.CrossSection]:
    return [r for r in cs.decompose() if r.area() > min_area]


def slab_solid(slab: Slab) -> mf.Manifold:
    fp = slab.footprint.offset(MARGIN, mf.JoinType.Round)
    tool = mf.Manifold.extrude(fp, GAP).translate((0, 0, -GAP / 2))
    return apply(tool, slab.frame)


def cut_with_slabs(mesh_or_manifold, slabs: list[Slab]) -> list[trimesh.Trimesh]:
    """Remove as lâminas e devolve os pedaços (componentes) resultantes."""
    m = mesh_or_manifold if isinstance(mesh_or_manifold, mf.Manifold) else to_manifold(mesh_or_manifold)
    if slabs:
        tools = mf.Manifold.batch_boolean([slab_solid(s) for s in slabs], mf.OpType.Add) if len(slabs) > 1 \
            else slab_solid(slabs[0])
        m = m - tools
    return [to_trimesh(c) for c in m.decompose() if c.volume() > 1e-6]


def hull_section(points2d) -> mf.CrossSection:
    pts = np.asarray(points2d, float)
    return mf.CrossSection.hull_points([tuple(p) for p in pts])
