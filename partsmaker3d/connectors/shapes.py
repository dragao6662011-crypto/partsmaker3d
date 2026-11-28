"""Geometria dos encaixes (sólidos reais, via Manifold3D).

Sistema local de cada junta: o plano de contato é z = 0 e o eixo +z aponta da
peça que recebe o pino para a peça que recebe a cavidade (direção de montagem).
O pino nasce um pouco abaixo do plano (ROOT) para se fundir de verdade com a
peça, sem faces coincidentes, e a cavidade também começa abaixo do plano.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import manifold3d as mf
import numpy as np
import trimesh

ROOT = 0.3  # mm de "raiz" do pino dentro da própria peça
SEGMENTS = 48

KINDS = {
    "cilindrico": "Pino cilíndrico",
    "chave": "Pino com chave antirrotação",
    "conico": "Pino cônico",
    "retangular": "Pino retangular",
    "ima": "Encaixe para ímãs",
}


@dataclass
class Connector:
    kind: str = "cilindrico"
    u: float = 0.0  # posição no plano (mm, sistema local)
    v: float = 0.0
    diameter: float = 6.0  # cilíndrico, chave, cônico (base), ímã
    height: float = 8.0  # altura do pino / espessura do ímã
    width: float = 5.0  # retangular
    length: float = 8.0  # retangular
    angle: float = 6.0  # conicidade (graus) do pino cônico
    rotation: float = 0.0  # giro no plano (graus): retangular e chave

    def footprint_radius(self) -> float:
        if self.kind == "retangular":
            return math.hypot(self.width, self.length) / 2
        return self.diameter / 2


@dataclass
class JointConfig:
    connectors: list[Connector] = field(default_factory=list)
    pin_on: str = "b"  # "a" = peça do lado positivo do corte, "b" = lado negativo
    profile: str = "PLA"
    fit: str = "deslizante"
    clearance: float = 0.15  # por lado
    depth_clearance: float = 0.30
    min_wall: float = 1.2

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "JointConfig":
        d = dict(d)
        d["connectors"] = [Connector(**c) for c in d.get("connectors", [])]
        return cls(**d)


# ------------------------------------------------------------------ quadro local
def frame_matrix(origin, axis) -> np.ndarray:
    """Matriz 4x4 local -> mundo (colunas u, v, eixo, origem)."""
    z = np.asarray(axis, float)
    z = z / np.linalg.norm(z)
    ref = np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(ref, z)
    u /= np.linalg.norm(u)
    v = np.cross(z, u)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = u, v, z, np.asarray(origin, float)
    return m


def apply(m: mf.Manifold, matrix: np.ndarray) -> mf.Manifold:
    return m.transform(np.asarray(matrix, float)[:3, :])


def to_manifold(mesh: trimesh.Trimesh) -> mf.Manifold:
    return mf.Manifold(mf.Mesh64(vert_properties=np.array(mesh.vertices, dtype=np.float64, order="C", copy=True),
                                 tri_verts=np.array(mesh.faces, dtype=np.uint64, order="C", copy=True)))


def to_trimesh(m: mf.Manifold) -> trimesh.Trimesh:
    out = m.to_mesh64()
    return trimesh.Trimesh(vertices=np.asarray(out.vert_properties[:, :3], dtype=np.float64),
                           faces=np.asarray(out.tri_verts, dtype=np.int64), process=False, validate=False)


# ------------------------------------------------------------------ sólidos
def _cyl(r: float, z0: float, z1: float, r_top: float | None = None) -> mf.Manifold:
    h = z1 - z0
    return mf.Manifold.cylinder(h, r, r if r_top is None else r_top, SEGMENTS).translate((0, 0, z0))


def _box(w: float, l: float, z0: float, z1: float) -> mf.Manifold:
    return mf.Manifold.cube((w, l, z1 - z0), True).translate((0, 0, (z0 + z1) / 2))


def _place(solid: mf.Manifold, c: Connector) -> mf.Manifold:
    if c.rotation:
        solid = solid.rotate((0, 0, c.rotation))
    return solid.translate((c.u, c.v, 0))


def pin_solid(c: Connector, extra: float = 0.0, extra_h: float = 0.0, chamfer: bool = True) -> mf.Manifold:
    """Pino no sistema local (de z=-ROOT até a altura). ``extra`` engorda o sólido
    por lado (usado para gerar a cavidade com folga)."""
    h = c.height + extra_h
    r = c.diameter / 2 + extra
    if c.kind == "cilindrico":
        ch = min(0.5, 0.12 * c.diameter) if chamfer and extra == 0 else 0.0
        s = _cyl(r, -ROOT, h - ch)
        if ch > 0:
            s = s + _cyl(r, h - ch, h, r_top=r - ch)
    elif c.kind == "conico":
        r_top = max(r - math.tan(math.radians(c.angle)) * c.height, 0.4 * r)
        s = _cyl(r, -ROOT, h, r_top=r_top + (0 if extra_h == 0 else 0))
    elif c.kind == "chave":
        s = _cyl(r, -ROOT, h)
        flat = c.diameter / 2 * 0.55 + extra  # chato lateral que impede o giro
        cut = _box(2 * r + 2, 2 * r + 2, -ROOT - 1, h + 1).translate((flat + r + 1, 0, 0))
        s = s - cut
    elif c.kind == "retangular":
        s = _box(c.width + 2 * extra, c.length + 2 * extra, -ROOT, h)
    else:
        raise ValueError(f"tipo sem pino: {c.kind}")
    return _place(s, c)


def magnet_pockets(c: Connector, clearance: float, depth_clearance: float):
    """Bolsões para ímãs: um em cada peça (lado do pino = z<0, lado da cavidade = z>0)."""
    r = c.diameter / 2 + clearance
    depth = c.height + depth_clearance
    below = _place(_cyl(r, -depth, ROOT), c)
    above = _place(_cyl(r, -ROOT, depth), c)
    return below, above


def cavity_solid(c: Connector, clearance: float, depth_clearance: float) -> mf.Manifold:
    return pin_solid(c, extra=clearance, extra_h=depth_clearance, chamfer=False)


def footprint_section(c: Connector, grow: float) -> mf.CrossSection:
    """Contorno 2D do encaixe no plano, engordado por ``grow``."""
    if c.kind == "retangular":
        cs = mf.CrossSection.square((c.width + 2 * grow, c.length + 2 * grow), True)
        if c.rotation:
            cs = cs.rotate(c.rotation)
    else:
        cs = mf.CrossSection.circle(c.diameter / 2 + grow, SEGMENTS)
    return cs.translate((c.u, c.v))
