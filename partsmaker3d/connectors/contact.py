"""FASE 1: análise da superfície de contato entre duas peças cortadas.

Tudo é calculado sobre a geometria real (Manifold3D), no sistema local da
junta (plano de contato em z = 0, +z apontando para a peça "a"):

* área e formato da superfície de contato (regiões, alongamento, irregularidade);
* inclinação em relação à mesa de impressão;
* maior círculo que cabe na superfície (afastado das bordas = das superfícies externas);
* profundidade disponível dentro de cada peça para um pino/cavidade de dado tamanho.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import manifold3d as mf
import numpy as np
import trimesh

from .shapes import apply, frame_matrix, to_manifold

EPS = 0.02  # mm: as seções são tiradas um pouco dentro de cada peça


@dataclass
class Region:
    section: mf.CrossSection
    area: float
    center: tuple[float, float]  # centro do maior círculo inscrito
    inscribed_radius: float
    centroid: tuple[float, float]
    major_angle: float  # graus, direção do eixo maior no plano
    major: float
    minor: float
    convexity: float  # área / área do contorno convexo

    @property
    def aspect(self) -> float:
        return self.major / max(self.minor, 1e-9)

    @property
    def shape_text(self) -> str:
        if self.convexity < 0.8:
            return "irregular"
        if self.aspect >= 1.6:
            return "alongada"
        return "arredondada"


@dataclass
class ContactAnalysis:
    frame: np.ndarray  # local -> mundo
    local_a: mf.Manifold  # peça "a" (z > 0) no sistema local
    local_b: mf.Manifold  # peça "b" (z < 0) no sistema local
    regions: list[Region] = field(default_factory=list)
    tilt_deg: float = 0.0

    @property
    def area(self) -> float:
        return sum(r.area for r in self.regions)

    @property
    def main(self) -> Region | None:
        return max(self.regions, key=lambda r: r.area) if self.regions else None


def _polygon_points(cs: mf.CrossSection) -> np.ndarray:
    polys = cs.to_polygons()
    pts = [np.asarray(p, float) for p in polys if len(p)]
    return np.vstack(pts) if pts else np.zeros((0, 2))


def inscribed_circle(cs: mf.CrossSection, tol: float = 0.02) -> tuple[tuple[float, float], float]:
    """Maior círculo dentro da região (centro, raio) por busca binária de recuo."""
    lo, hi = 0.0, max(np.ptp(np.asarray(cs.bounds()).reshape(2, 2), axis=0)) / 2 + 1
    while hi - lo > tol:
        mid = (lo + hi) / 2
        if cs.offset(-mid, mf.JoinType.Round).is_empty():
            hi = mid
        else:
            lo = mid
    core = cs.offset(-lo * 0.98, mf.JoinType.Round)
    pts = _polygon_points(core if not core.is_empty() else cs)
    c = pts.mean(axis=0) if len(pts) else np.zeros(2)
    return (float(c[0]), float(c[1])), float(lo)


def _principal(cs: mf.CrossSection):
    pts = _polygon_points(cs)
    if len(pts) < 3:
        return 0.0, 0.0, 0.0, (0.0, 0.0)
    centroid = pts.mean(axis=0)
    cov = np.cov((pts - centroid).T)
    w, vecs = np.linalg.eigh(cov)
    major_vec = vecs[:, int(np.argmax(w))]
    angle = math.degrees(math.atan2(major_vec[1], major_vec[0]))
    rot = cs.rotate(-angle)
    b = np.asarray(rot.bounds()).reshape(2, 2)
    ext = b[1] - b[0]
    if ext[0] < ext[1]:
        angle += 90.0
    return angle, float(max(ext)), float(min(ext)), (float(centroid[0]), float(centroid[1]))


def analyze_contact(mesh_a: trimesh.Trimesh, mesh_b: trimesh.Trimesh, origin, normal) -> ContactAnalysis:
    frame = frame_matrix(origin, normal)
    inv = np.linalg.inv(frame)
    la = apply(to_manifold(mesh_a), inv)
    lb = apply(to_manifold(mesh_b), inv)
    contact = la.slice(EPS) ^ lb.slice(-EPS)
    n = np.asarray(normal, float) / np.linalg.norm(normal)
    tilt = math.degrees(math.acos(min(1.0, abs(float(n[2])))))
    result = ContactAnalysis(frame=frame, local_a=la, local_b=lb, tilt_deg=tilt)
    for part in contact.decompose():
        area = float(part.area())
        if area < 0.5:  # mm²: migalhas
            continue
        center, radius = inscribed_circle(part)
        angle, major, minor, centroid = _principal(part)
        hull = part.hull()
        convexity = area / max(float(hull.area()), 1e-9)
        result.regions.append(Region(part, area, center, radius, centroid, angle, major, minor, convexity))
    result.regions.sort(key=lambda r: -r.area)
    return result


def fits_in_region(region_or_cs, footprint: mf.CrossSection) -> bool:
    cs = region_or_cs.section if isinstance(region_or_cs, Region) else region_or_cs
    outside = footprint - cs
    return float(outside.area()) <= 1e-4 * max(float(footprint.area()), 1e-9)


def depth_available(local: mf.Manifold, footprint: mf.CrossSection, side: int, wall: float,
                    hmax: float = 60.0, tol: float = 0.1) -> float:
    """Maior profundidade h tal que o furo (já engordado pela folga) + ``wall``
    de parede em volta e no fundo cabe inteiro dentro da peça.

    ``side`` = +1 mede para dentro da peça em z>0; -1 para a peça em z<0.
    """
    grown = footprint.offset(wall, mf.JoinType.Round)
    b = np.asarray(grown.bounds()).reshape(2, 2)
    # recorta a peça numa caixa em volta do furo (bem mais rápido)
    box = mf.Manifold.cube((b[1][0] - b[0][0] + 2, b[1][1] - b[0][1] + 2, hmax + wall + 2), True)
    box = box.translate(((b[0][0] + b[1][0]) / 2, (b[0][1] + b[1][1]) / 2, side * (hmax + wall + 2) / 2))
    local_crop = local ^ box

    def fits(h: float) -> bool:
        probe = mf.Manifold.extrude(grown, h + wall)
        probe = probe.translate((0, 0, 0.05)) if side > 0 else probe.mirror((0, 0, 1)).translate((0, 0, -0.05))
        outside = (probe - local_crop).volume()
        return outside <= 1e-4 * max(probe.volume(), 1e-9)

    if not fits(0.2):
        return 0.0
    lo, hi = 0.2, hmax
    if fits(hi):
        return hi
    while hi - lo > tol:
        mid = (lo + hi) / 2
        if fits(mid):
            lo = mid
        else:
            hi = mid
    return lo
