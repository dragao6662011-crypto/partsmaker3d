"""Corte seguindo as cores pintadas.

Para cada fronteira entre duas cores (por exemplo, o contorno do pescoço entre
"Cabeça" e "Corpo"):
1. ajusta um plano ao contorno (o corte de verdade é plano, para o encaixe ficar firme);
2. pega a seção do modelo nesse plano e usa só a região que o contorno envolve
   (o pescoço; o cabelo que cruza o mesmo plano fica de fora);
3. corta só essa região com uma lâmina fina (ver ``slab.py``).
Depois, cada pedaço resultante vai para a cor que mais aparece nele.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from ..connectors.shapes import to_manifold
from ..cutting.plane_cut import CutError
from .labels import Segmentation, fill_unassigned, face_adjacency_lists
from .slab import GAP, Slab, cut_with_slabs, hull_section, local_section, section_regions


@dataclass
class Boundary:
    a: int
    b: int
    vertices: np.ndarray  # índices dos vértices do contorno


@dataclass
class Check:
    label: str
    ok: bool
    detail: str = ""


@dataclass
class SplitResult:
    pieces: list[tuple[str, trimesh.Trimesh, tuple]]  # (nome, malha, cor)
    joints: list[tuple[str, str, dict]]  # (peça do lado +, peça do lado -, plano)
    notes: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    slabs: list[Slab] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return all(c.ok for c in self.checks)


def boundaries(mesh: trimesh.Trimesh, labels: np.ndarray, min_vertices: int = 3) -> list[Boundary]:
    adj = mesh.face_adjacency
    edges = mesh.face_adjacency_edges
    la, lb = labels[adj[:, 0]], labels[adj[:, 1]]
    diff = la != lb
    out = []
    if not diff.any():
        return out
    pa, pb = np.minimum(la[diff], lb[diff]), np.maximum(la[diff], lb[diff])
    e = edges[diff]
    for a, b in sorted(set(zip(pa.tolist(), pb.tolist()))):
        sel = e[(pa == a) & (pb == b)]
        verts, inv = np.unique(sel.ravel(), return_inverse=True)
        inv = inv.reshape(-1, 2)
        n = len(verts)
        g = coo_matrix((np.ones(len(inv)), (inv[:, 0], inv[:, 1])), shape=(n, n))
        k, comp = connected_components(g, directed=False)
        for c in range(k):
            vs = verts[comp == c]
            if len(vs) >= min_vertices:
                out.append(Boundary(a, b, vs))
    return out


def fit_plane(points: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """Centro, normal e "planicidade" (0 = perfeitamente plano) de um contorno."""
    c = points.mean(axis=0)
    w, v = np.linalg.eigh(np.cov((points - c).T))
    n = v[:, 0]
    flat = float(np.sqrt(max(w[0], 0)) / max(np.sqrt(max(w[2], 1e-12)), 1e-9))
    return c, n, flat


def _orient(mesh, labels, boundary: Boundary, origin, normal) -> np.ndarray:
    """Normal apontando para o lado da cor ``a``."""
    near = np.isin(mesh.faces, boundary.vertices).any(axis=1)
    fa = near & (labels == boundary.a)
    fb = near & (labels == boundary.b)
    cen = mesh.triangles_center
    da = ((cen[fa] - origin) @ normal).mean() if fa.any() else 0.0
    db = ((cen[fb] - origin) @ normal).mean() if fb.any() else 0.0
    return normal if da - db >= 0 else -normal


def _snap_to_hint(seg: Segmentation, boundary: Boundary, origin, normal):
    for h in seg.hints:
        if {h.a, h.b} != {boundary.a, boundary.b}:
            continue
        hn = np.asarray(h.normal, float) / np.linalg.norm(h.normal)
        if abs(float(hn @ normal)) < np.cos(np.radians(12)):
            continue
        if abs(float((origin - h.origin) @ hn)) > 2.0:
            continue
        # o centro do contorno precisa cair dentro da região sugerida
        return np.asarray(h.origin, float), (hn if h.a == boundary.a else -hn)
    return None


def plan_slabs(mesh: trimesh.Trimesh, seg: Segmentation, manifold=None) -> tuple[list[Slab], list[str]]:
    m = manifold if manifold is not None else to_manifold(mesh)
    labels = seg.labels
    notes = []
    slabs = []
    for bd in boundaries(mesh, labels):
        pts = mesh.vertices[bd.vertices]
        origin, normal, flat = fit_plane(pts)
        snapped = _snap_to_hint(seg, bd, origin, normal)
        if snapped is not None:
            origin, normal = snapped
        else:
            normal = _orient(mesh, labels, bd, origin, normal)
        cs, frame = local_section(m, origin, normal)
        inv = np.linalg.inv(frame)
        loop2d = (np.c_[pts, np.ones(len(pts))] @ inv.T)[:, :2]
        hull = hull_section(loop2d)
        hull_area = float(hull.area())
        if hull_area < 0.05:
            continue
        regions = section_regions(cs)
        chosen = [r for r in regions if (r ^ hull).area() >= 0.5 * r.area()]
        if not chosen and regions:
            best = max(regions, key=lambda r: (r ^ hull).area())
            if (best ^ hull).area() >= 0.4 * hull_area and best.area() <= 3.0 * hull_area:
                chosen = [best]
        names = (seg.parts[bd.a].name, seg.parts[bd.b].name)
        if not chosen:
            notes.append(f"A fronteira entre {names[0]} e {names[1]} não envolve uma ligação "
                         "(parece uma mancha pintada na superfície); ela foi ignorada.")
            continue
        total = sum(r.area() for r in chosen)
        if total > 3.0 * hull_area and snapped is None:
            notes.append(f"A fronteira entre {names[0]} e {names[1]} não dá a volta completa na ligação; "
                         "pinte o contorno inteiro para separar ali.")
            continue
        fp = chosen[0]
        for r in chosen[1:]:
            fp = fp + r
        slabs.append(Slab(origin, normal, fp, bd.a, bd.b))
    return slabs, notes


def _cap_mask(comp: trimesh.Trimesh, slabs) -> np.ndarray:
    mask = np.zeros(len(comp.faces), bool)
    cen, fn = comp.triangles_center, comp.face_normals
    for s in slabs:
        n = np.asarray(s.normal, float) / np.linalg.norm(s.normal)
        mask |= (np.abs((cen - s.origin) @ n) < GAP) & (np.abs(fn @ n) > 0.99)
    return mask


def split_by_labels(mesh: trimesh.Trimesh, seg: Segmentation) -> SplitResult:
    """Separa a malha conforme as cores (pesado: rodar em segundo plano)."""
    seg = seg.copy()
    csr = face_adjacency_lists(mesh)
    fill_unassigned(seg.labels, csr)
    m = to_manifold(mesh)
    if m.status().name != "NoError" or m.is_empty():
        raise CutError("A malha não é um sólido fechado. Corrija a malha antes de separar.", needs_repair=True)
    slabs, notes = plan_slabs(mesh, seg, m)
    comps = cut_with_slabs(m, slabs)
    # cada pedaço vai para a cor que mais aparece nele (por área)
    tree = cKDTree(mesh.triangles_center)
    orig_area = mesh.area_faces
    by_label: dict[int, list] = {}
    mixed = set()
    for comp in comps:
        _, idx = tree.query(comp.triangles_center)
        lab = seg.labels[idx]
        w = comp.area_faces.copy()
        w[_cap_mask(comp, slabs)] = 0.0  # tampas do corte não votam
        votes = np.bincount(lab, weights=w, minlength=len(seg.parts))
        order = np.argsort(votes)[::-1]
        win = int(order[0])
        if len(order) > 1 and votes[order[1]] > 0.15 * votes.sum():
            mixed.add(tuple(sorted((win, int(order[1])))))
        by_label.setdefault(win, []).append(comp)
    del orig_area
    for a, b in sorted(mixed):
        notes.append(f"{seg.parts[a].name} e {seg.parts[b].name} continuam ligados em algum ponto que a "
                     "pintura não fecha (ex.: cabelo encostando no ombro). Pinte o contorno dessa ligação.")
    pieces = []
    for li, part in enumerate(seg.parts):
        if li not in by_label:
            continue
        group = by_label[li]
        mesh_l = group[0] if len(group) == 1 else trimesh.util.concatenate(group)
        pieces.append((part.name, mesh_l, part.color))
    missing = [p.name for i, p in enumerate(seg.parts) if i not in by_label and (seg.labels == i).any()]
    if missing:
        notes.append("Não viraram peça separada: " + ", ".join(missing) + ".")
    names = {i: seg.parts[i].name for i in by_label}
    joints = []
    for s in slabs:
        if s.a in names and s.b in names and s.a != s.b:
            joints.append((names[s.a], names[s.b], s.to_dict()))
    vol = abs(mesh.volume)
    total = sum(abs(p.volume) for _, p, _ in pieces)
    checks = [
        Check("Peças fechadas", all(p.is_watertight for _, p, _ in pieces), "prontas para o fatiador"),
        Check("Volume preservado", abs(total - vol) <= 0.01 * vol + 1e-6,
              f"{total / 1000:.2f} de {vol / 1000:.2f} cm³"),
        Check("Mais de uma peça", len(pieces) >= 2, f"{len(pieces)} peças"),
    ]
    return SplitResult(pieces, joints, notes, checks, slabs)
