"""Corte por plano com tampas fechadas.

O corte usa o Manifold3D, que só aceita malhas fechadas (manifold) e garante
que as duas metades saem fechadas, com a superfície de corte preenchida.
A geometria é passada em float64 (Mesh64), sem perda de precisão.

Depois de cada corte, ``validate_cut`` confere:
  1. se a geometria foi realmente separada (cada peça de um lado do plano);
  2. se as superfícies de corte foram fechadas (peças estanques);
  3. se as peças têm volume válido e a soma bate com o original;
  4. se a escala original foi mantida.
Um corte que não passa nas verificações não é aplicado ao projeto.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import trimesh

try:
    import manifold3d as mf
except ImportError:  # pragma: no cover
    mf = None

from ..core.mesh_validation import component_stats

AXES = ("x", "y", "z")
# Para cada eixo base k: (i, j) perpendiculares formando uma base destra (i, j, k).
_PERP = {"x": (1, 2), "y": (2, 0), "z": (0, 1)}
_INDEX = {"x": 0, "y": 1, "z": 2}

VOLUME_TOLERANCE = 1e-3  # 0,1% de diferença máxima na soma dos volumes


class CutError(Exception):
    """Erro de corte com mensagem pronta para o usuário."""

    def __init__(self, message: str, needs_repair: bool = False):
        super().__init__(message)
        self.needs_repair = needs_repair


@dataclass(frozen=True)
class CutPlane:
    origin: tuple[float, float, float]
    normal: tuple[float, float, float]

    @property
    def n(self) -> np.ndarray:
        v = np.asarray(self.normal, dtype=float)
        return v / np.linalg.norm(v)

    @property
    def o(self) -> np.ndarray:
        return np.asarray(self.origin, dtype=float)

    @property
    def offset(self) -> float:
        return float(np.dot(self.n, self.o))

    def signed_distance(self, points) -> np.ndarray:
        return (np.asarray(points, dtype=float) - self.o) @ self.n

    def to_dict(self) -> dict:
        return {"origem": [float(x) for x in self.origin], "normal": [float(x) for x in self.n]}


@dataclass
class PlaneControls:
    """Parâmetros que o usuário ajusta no painel."""

    axis: str = "z"
    position: float = 0.0  # coordenada (mm) do plano no eixo base, medida no centro da peça
    tilt_a: float = 0.0  # graus
    tilt_b: float = 0.0  # graus
    flipped: bool = False


def plane_from_controls(bounds, c: PlaneControls) -> CutPlane:
    lo, hi = np.asarray(bounds, dtype=float)
    center = (lo + hi) / 2
    k = _INDEX[c.axis]
    i, j = _PERP[c.axis]
    a, b = math.radians(c.tilt_a), math.radians(c.tilt_b)
    local = (math.sin(b) * math.cos(a), -math.sin(a), math.cos(b) * math.cos(a))
    n = np.zeros(3)
    n[i], n[j], n[k] = local
    if c.flipped:
        n = -n
    origin = center.copy()
    origin[k] = c.position
    return CutPlane(tuple(origin), tuple(n))


def controls_from_plane(bounds, plane: CutPlane, prefer_axis: str | None = None) -> PlaneControls:
    """Inverso de ``plane_from_controls`` (usado quando o plano é arrastado no 3D)."""
    n = plane.n
    k = int(np.argmax(np.abs(n))) if prefer_axis is None else _INDEX[prefer_axis]
    if abs(n[k]) < 1e-6:
        k = int(np.argmax(np.abs(n)))
    axis = AXES[k]
    flipped = n[k] < 0
    nl = -n if flipped else n
    i, j = _PERP[axis]
    tilt_a = -math.degrees(math.asin(max(-1.0, min(1.0, nl[j]))))
    tilt_b = math.degrees(math.atan2(nl[i], nl[k]))
    lo, hi = np.asarray(bounds, dtype=float)
    center = (lo + hi) / 2
    t = float(np.dot(n, plane.o - center) / n[k])
    return PlaneControls(axis, float(center[k] + t), float(tilt_a), float(tilt_b), bool(flipped))


# ------------------------------------------------------------------ nomes
_SIDE_NAMES = {
    (2, 1): "superior", (2, -1): "inferior",
    (0, 1): "direita", (0, -1): "esquerda",
    (1, 1): "trás", (1, -1): "frente",
}


def side_names(plane: CutPlane) -> tuple[str, str]:
    """Nome das partes do lado positivo e negativo da normal."""
    n = plane.n
    k = int(np.argmax(np.abs(n)))
    s = 1 if n[k] >= 0 else -1
    return _SIDE_NAMES[(k, s)], _SIDE_NAMES[(k, -s)]


# ------------------------------------------------------------------ corte
def _to_manifold(mesh: trimesh.Trimesh):
    if mf is None:
        raise CutError("A biblioteca manifold3d não está instalada (pip install manifold3d).")
    m = mf.Manifold(mf.Mesh64(vert_properties=np.array(mesh.vertices, dtype=np.float64, order="C", copy=True),
                              tri_verts=np.array(mesh.faces, dtype=np.uint64, order="C", copy=True)))
    status = m.status()
    if status != mf.Error.NoError or m.is_empty():
        raise CutError(
            "Esta peça não é uma malha fechada (tem buracos ou geometria não-manifold), "
            "então o corte não conseguiria fechar as superfícies. Corrija a malha antes de cortar.",
            needs_repair=True,
        )
    return m


def _from_manifold(m) -> trimesh.Trimesh:
    out = m.to_mesh64()
    return trimesh.Trimesh(vertices=np.asarray(out.vert_properties[:, :3], dtype=np.float64),
                           faces=np.asarray(out.tri_verts, dtype=np.int64), process=False, validate=False)


@dataclass
class Check:
    label: str
    ok: bool
    detail: str = ""


@dataclass
class CutResult:
    plane: CutPlane
    positive: trimesh.Trimesh
    negative: trimesh.Trimesh
    checks: list[Check] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return all(c.ok for c in self.checks)


def cut_mesh(mesh: trimesh.Trimesh, plane: CutPlane) -> CutResult:
    d = plane.signed_distance(mesh.vertices)
    if d.min() >= 0 or d.max() <= 0:
        raise CutError("O plano de corte não atravessa a peça. Mova o plano para dentro do modelo.")
    m = _to_manifold(mesh)
    pos, neg = m.split_by_plane(tuple(float(x) for x in plane.n), plane.offset)
    a, b = _from_manifold(pos), _from_manifold(neg)
    if len(a.faces) == 0 or len(b.faces) == 0:
        raise CutError("O corte não gerou duas peças. Mova o plano para dentro do modelo.")
    result = CutResult(plane, a, b)
    result.checks = validate_cut(mesh, a, b, plane)
    names = side_names(plane)
    for name, piece in zip(names, (a, b)):
        n, _ = component_stats(piece)
        if n > 1:
            result.notes.append(
                f"A parte {name} ficou com {n} pedaços soltos (o plano passou por mais de uma região). "
                "Use “Separar componentes” se quiser cada um como peça."
            )
    return result


def validate_cut(original: trimesh.Trimesh, a: trimesh.Trimesh, b: trimesh.Trimesh,
                 plane: CutPlane) -> list[Check]:
    checks: list[Check] = []
    diag = float(np.linalg.norm(original.extents)) or 1.0
    tol = 1e-6 * diag + 1e-9

    sep = (len(a.faces) > 0 and len(b.faces) > 0
           and plane.signed_distance(a.vertices).min() >= -tol
           and plane.signed_distance(b.vertices).max() <= tol)
    checks.append(Check("Geometria separada", bool(sep), "cada peça fica de um lado do plano"))

    closed = all(m.is_watertight and m.is_winding_consistent for m in (a, b))
    checks.append(Check("Superfícies de corte fechadas", closed,
                        "as duas peças são sólidos fechados" if closed else "alguma peça ficou aberta"))

    va, vb = (float(m.volume) if m.is_watertight else float("nan") for m in (a, b))
    v0 = float(original.volume)
    vol_ok = va > 0 and vb > 0 and v0 > 0 and abs(va + vb - v0) / v0 < VOLUME_TOLERANCE
    checks.append(Check("Volume válido", bool(vol_ok),
                        f"{va / 1000:.2f} cm³ + {vb / 1000:.2f} cm³ = {(va + vb) / 1000:.2f} cm³ "
                        f"(original {v0 / 1000:.2f} cm³)".replace(".", ",")))

    lo = np.minimum(a.bounds[0], b.bounds[0])
    hi = np.maximum(a.bounds[1], b.bounds[1])
    scale_ok = np.allclose(lo, original.bounds[0], atol=1e-5 * diag) and \
        np.allclose(hi, original.bounds[1], atol=1e-5 * diag)
    checks.append(Check("Escala original mantida", bool(scale_ok), "dimensões do conjunto inalteradas"))
    return checks


def section_extents(mesh: trimesh.Trimesh, plane: CutPlane):
    """Tamanho da seção (área de contato) no plano: (largura, altura) em mm, ou None."""
    try:
        lines = trimesh.intersections.mesh_plane(mesh, plane.n, plane.o)
    except Exception:  # noqa: BLE001
        return None
    if lines is None or len(lines) == 0:
        return None
    pts = lines.reshape(-1, 3) - plane.o
    n = plane.n
    ref = np.array([1.0, 0, 0]) if abs(n[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(n, ref)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    pu, pv = pts @ u, pts @ v
    w, h = float(pu.max() - pu.min()), float(pv.max() - pv.min())
    return (max(w, h), min(w, h))
