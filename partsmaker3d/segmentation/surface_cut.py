"""Corte que segue exatamente a pintura (quando a ligação não é plana).

Exemplo: o cabelo encostado nos ombros e nas costas. A fronteira entre "Cabeça" e
"Corpo" deixa de ser um anel plano no pescoço e vira um contorno torto, que passa
pelo pescoço e pelos pontos onde o cabelo toca a roupa. Um plano não separa isso
sem cortar o cabelo, então aqui o modelo é aberto ao longo da fronteira pintada e
cada abertura é fechada com uma "tampa" (a mesma nos dois lados, com a orientação
invertida). As peças saem fechadas e se encaixam exatamente uma na outra.

Uma mancha pintada em cima da superfície (um contorno que não envolve nada além de
uma casca fina) não vira peça: ela é detectada pela proporção entre a área pintada
e a área da tampa e devolvida à parte vizinha.
"""
from __future__ import annotations

from dataclasses import dataclass

import manifold3d as mf
import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

STAIN_RATIO = 1.6  # área pintada / área da tampa abaixo disso = mancha na superfície


@dataclass
class SurfaceJoint:
    a: int  # rótulo do lado para onde a normal aponta
    b: int
    origin: np.ndarray
    normal: np.ndarray
    area: float

    def to_dict(self) -> dict:
        n = np.asarray(self.normal, float)
        return {"origem": [float(x) for x in self.origin], "normal": [float(x) for x in n / np.linalg.norm(n)],
                "superficie": True}


@dataclass
class SurfaceSplit:
    pieces: list[trimesh.Trimesh]
    joints: list[SurfaceJoint]
    stains: list[tuple[int, int]]  # pares de rótulos ignorados por serem mancha
    failed: list[tuple[int, int]]  # pares que não deu para fechar


def _loops(directed: np.ndarray) -> list[list[int]] | None:
    """Ciclos formados por arestas orientadas (cada vértice com uma entrada e uma saída)."""
    nxt: dict[int, list[int]] = {}
    for u, v in directed.tolist():
        nxt.setdefault(u, []).append(v)
    loops = []
    while nxt:
        start = next(iter(nxt))
        loop = [start]
        cur = start
        while True:
            outs = nxt.get(cur)
            if not outs:
                return None
            v = outs.pop()
            if not outs:
                del nxt[cur]
            if v == start:
                break
            loop.append(v)
            cur = v
            if len(loop) > len(directed) + 1:
                return None
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def _plane(points: np.ndarray):
    c = points.mean(axis=0)
    _, v = np.linalg.eigh(np.cov((points - c).T))
    return c, v[:, 0], v[:, 2], v[:, 1]


def cap_triangles(points: np.ndarray, order: list[int]) -> tuple[np.ndarray, np.ndarray | None]:
    """Triângulos que fecham o contorno ``order`` (índices em ``points``).

    Os triângulos percorrem as arestas do contorno no mesmo sentido de ``order``.
    Devolve (triângulos, ponto extra ou None). Sem ponto extra quando a projeção no
    plano médio é um polígono simples; senão, leque a partir do centro.
    """
    pts = points[order]
    c, n, e1, e2 = _plane(pts)
    uv = np.c_[(pts - c) @ e1, (pts - c) @ e2]
    signed = 0.5 * float(np.sum(uv[:, 0] * np.roll(uv[:, 1], -1) - np.roll(uv[:, 0], -1) * uv[:, 1]))
    flip = signed < 0
    q = uv * np.array([1.0, -1.0]) if flip else uv
    k = len(order)
    try:
        tri = np.asarray(mf.triangulate([q], 1e-9), dtype=np.int64).reshape(-1, 3)
    except Exception:  # noqa: BLE001
        tri = np.zeros((0, 3), np.int64)
    ok = len(tri) == k - 2
    if ok:
        a, b, cc = q[tri[:, 0]], q[tri[:, 1]], q[tri[:, 2]]
        area = 0.5 * ((b[:, 0] - a[:, 0]) * (cc[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (cc[:, 0] - a[:, 0]))
        ok = bool(np.all(area > -1e-12)) and abs(float(area.sum()) - abs(signed)) <= 1e-3 * abs(signed) + 1e-9
        if ok:
            # cada aresta do contorno precisa aparecer exatamente uma vez, no mesmo sentido
            e = np.r_[tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]
            ring = {(i, (i + 1) % k) for i in range(k)}
            got = {(int(x), int(y)) for x, y in e}
            ok = ring <= got
    if ok:
        return np.asarray(order, np.int64)[tri], None
    # leque a partir do centro (sempre fecha; usado em contornos muito tortos)
    center = pts.mean(axis=0)
    o = np.asarray(order, np.int64)
    fan = np.c_[o, np.roll(o, -1), np.full(k, -1)]
    return fan, center


def split_along_paint(mesh: trimesh.Trimesh, labels: np.ndarray, seam_edges: np.ndarray) -> SurfaceSplit:
    """Abre a malha ao longo de ``seam_edges`` (pares de vértices) e fecha cada abertura."""
    seam_edges = np.sort(np.asarray(seam_edges, np.int64).reshape(-1, 2), axis=1)
    n_f = len(mesh.faces)
    adj = mesh.face_adjacency
    adj_e = np.sort(mesh.face_adjacency_edges, axis=1)
    key = adj_e[:, 0] * (len(mesh.vertices) + 1) + adj_e[:, 1]
    seam_keys = set((seam_edges[:, 0] * (len(mesh.vertices) + 1) + seam_edges[:, 1]).tolist())
    stains: list[tuple[int, int]] = []
    failed: list[tuple[int, int]] = []
    blocked = np.isin(key, np.fromiter(seam_keys, np.int64, len(seam_keys))) if seam_keys else np.zeros(len(key), bool)

    for _round in range(4):
        keep = adj[~blocked]
        g = coo_matrix((np.ones(len(keep)), (keep[:, 0], keep[:, 1])), shape=(n_f, n_f))
        n_comp, comp = connected_components(g, directed=False)
        # arestas cortadas que de fato separam dois pedaços
        cut = blocked & (comp[adj[:, 0]] != comp[adj[:, 1]])
        if not cut.any():
            return SurfaceSplit([mesh.copy()], [], stains, failed)
        # tampa por componente: área pintada vs. área da abertura (aproximada)
        caps = _build_caps(mesh, comp, adj, cut)
        if caps is None:
            failed.extend(sorted({tuple(sorted((int(labels[f0]), int(labels[f1])))) for f0, f1 in adj[cut]}))
            return SurfaceSplit([mesh.copy()], [], stains, failed)
        area_f = mesh.area_faces
        comp_area = np.bincount(comp, weights=area_f, minlength=n_comp)
        cap_area = np.zeros(n_comp)
        for c, _loop_key, tris, extra, _sign in caps:
            cap_area[c] += _tri_area(mesh.vertices, tris, extra)
        stain = [c for c in range(n_comp) if cap_area[c] > 0 and comp_area[c] < STAIN_RATIO * cap_area[c]]
        if not stain:
            break
        # mancha: libera as arestas em volta desse pedaço e tenta de novo
        sset = np.zeros(n_comp, bool)
        sset[stain] = True
        release = cut & (sset[comp[adj[:, 0]]] | sset[comp[adj[:, 1]]])
        for f0, f1 in adj[release]:
            pair = tuple(sorted((int(labels[f0]), int(labels[f1]))))
            if pair not in stains:
                stains.append(pair)
        blocked = blocked & ~release
    else:
        return SurfaceSplit([mesh.copy()], [], stains, failed)

    pieces = []
    verts = np.asarray(mesh.vertices, float)
    for c in range(n_comp):
        faces = [mesh.faces[comp == c]]
        extra_pts = []
        base = len(verts)
        for cc, lkey, tris, extra, _sign in caps:
            if cc != c:
                continue
            t = tris.copy()
            if extra is not None:
                t[t < 0] = base + len(extra_pts)
                extra_pts.append(extra)
            faces.append(t)
        allv = np.vstack([verts] + ([np.asarray(extra_pts)] if extra_pts else []))
        f = np.vstack(faces)
        used = np.unique(f)
        remap = np.full(len(allv), -1, np.int64)
        remap[used] = np.arange(len(used))
        piece = trimesh.Trimesh(allv[used], remap[f], process=False)
        pieces.append(piece)
    # juntas: uma por par de peças, com a normal apontando para o lado do rótulo "a"
    by_pair: dict[tuple[int, int], list] = {}
    for c, lkey, tris, extra, sign in caps:
        if sign == 1:
            by_pair.setdefault(lkey[:2], []).append((tris, extra))
    joints = []
    for (c0, c1), caps01 in by_pair.items():
        total = np.zeros(3)
        area = 0.0
        center = np.zeros(3)
        for tris, extra in caps01:
            nrm, ar = _tri_normal(verts, tris, extra)
            total += nrm * ar
            area += ar
            v = _verts_with(verts, tris, extra)
            t = np.where(tris < 0, len(verts), tris)
            center += v[np.unique(t)].mean(axis=0) * ar
        if area <= 1e-9 or np.linalg.norm(total) < 1e-9:
            continue
        # a tampa do pedaço c0 aponta para fora dele, isto é, para o pedaço c1
        l0 = int(np.bincount(labels[comp == c0]).argmax())
        l1 = int(np.bincount(labels[comp == c1]).argmax())
        joints.append(SurfaceJoint(l1, l0, center / area, total / np.linalg.norm(total), area))
    return SurfaceSplit(pieces, joints, stains, failed)


def _build_caps(mesh, comp, adj, cut):
    """Aberturas entre cada par de pedaços e a tampa de cada uma.

    Os ciclos são montados uma vez por par de pedaços (sempre a partir do mesmo lado),
    e o outro lado recebe a mesma tampa invertida. Assim as duas peças ficam com
    exatamente a mesma face de contato, mesmo quando o contorno tem pontos de "8".
    """
    faces = mesh.faces
    edges = mesh.face_adjacency_edges[cut]
    pairs = adj[cut]
    groups: dict[tuple[int, int], list] = {}
    for (f0, f1), (u, v) in zip(pairs.tolist(), edges.tolist()):
        c0, c1 = int(comp[f0]), int(comp[f1])
        if c0 > c1:
            c0, c1, f0, f1 = c1, c0, f1, f0
        tri = faces[f0].tolist()
        i = tri.index(u)
        d = (u, v) if tri[(i + 1) % 3] == v else (v, u)  # sentido da aresta na face do lado c0
        groups.setdefault((c0, c1), []).append(d)
    pts = np.asarray(mesh.vertices, float)
    out = []
    for (c0, c1), dedges in groups.items():
        loops = _loops(np.asarray(dedges, np.int64))
        if loops is None:
            return None
        for loop in loops:
            lkey = (c0, c1, frozenset(loop))
            tris, extra = cap_triangles(pts, loop[::-1])  # tampa do lado c0 (sentido contrário)
            out.append((c0, lkey, tris, extra, 1))
            out.append((c1, lkey, tris[:, ::-1].copy(), extra, -1))
    return out


def _tri_area(vertices, tris, extra) -> float:
    v = _verts_with(vertices, tris, extra)
    t = np.where(tris < 0, len(vertices), tris)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    # área "projetada" (vetorial): só depende do contorno, não de como ele foi triangulado;
    # uma tampa ondulada não parece maior do que a abertura realmente é
    return float(0.5 * np.linalg.norm(np.cross(b - a, c - a).sum(axis=0)))


def _tri_normal(vertices, tris, extra):
    v = _verts_with(vertices, tris, extra)
    t = np.where(tris < 0, len(vertices), tris)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    cr = np.cross(b - a, c - a)
    s = cr.sum(axis=0)
    norm = float(np.linalg.norm(s))
    if norm < 1e-12:
        return np.array([0.0, 0.0, 1.0]), 0.0
    return s / norm, float(0.5 * np.linalg.norm(cr, axis=1).sum())


def _verts_with(vertices, tris, extra):
    v = np.asarray(vertices, float)
    if extra is not None:
        v = np.vstack([v, np.asarray(extra, float)[None]])
    return v
