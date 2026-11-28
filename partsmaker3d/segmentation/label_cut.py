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

import manifold3d as mf
import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from ..connectors.shapes import apply, to_manifold, to_trimesh
from ..cutting.plane_cut import CutError
from .labels import Segmentation, clean_specks, fill_unassigned, face_adjacency_lists
from .surface_cut import SurfaceJoint, split_along_paint
from .slab import GAP, Slab, cut_with_slabs, hull_section, local_section, section_regions


@dataclass
class Boundary:
    a: int
    b: int
    vertices: np.ndarray  # índices dos vértices do contorno
    edges: np.ndarray | None = None  # pares de vértices (arestas do contorno)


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
        ecomp = comp[inv[:, 0]]
        for c in range(k):
            vs = verts[comp == c]
            if len(vs) >= min_vertices:
                out.append(Boundary(a, b, vs, sel[ecomp == c]))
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


def _snap_to_hint(seg: Segmentation, boundary: Boundary, origin, normal, pts=None, edge: float = 0.0):
    """Plano sugerido (Contorno ou identificação automática) para esta fronteira, se a pintura
    ATUAL ainda está nele. Se o usuário retocou com o pincel e a cor saiu do plano, vale a
    pintura (a sugestão antiga é ignorada)."""
    for h in reversed(seg.hints):  # o mais recente (corte reto do Contorno) vale primeiro
        if {h.a, h.b} != {boundary.a, boundary.b}:
            continue
        hn = np.asarray(h.normal, float) / np.linalg.norm(h.normal)
        if abs(float(hn @ normal)) < np.cos(np.radians(12)):
            continue
        if abs(float((origin - h.origin) @ hn)) > 2.0:
            continue
        if pts is not None:
            dist = np.abs((pts - h.origin) @ hn)
            if float(np.median(dist)) > max(2.5 * edge, 0.05) or float(np.percentile(dist, 90)) > max(6 * edge, 0.2):
                continue  # a pintura mudou desde a sugestão
        # o centro do contorno precisa cair dentro da região sugerida
        return np.asarray(h.origin, float), (hn if h.a == boundary.a else -hn)
    return None


def _paint_plane(mesh, labels, bd: Boundary, pts, origin, normal):
    """Ajusta o plano à pintura quando a fronteira não é plana (ex.: abas do paletó descendo
    sobre a calça). Procura o plano que passa pelo maior trecho reto da fronteira (RANSAC) e
    fica com ele se trocar menos cor pintada que o plano médio. Fronteira plana: não muda nada."""
    n0 = normal / np.linalg.norm(normal)
    if len(pts) < 12:
        return origin, n0
    edge = float(np.median(mesh.edges_unique_length))
    tol = 2.0 * edge
    if float(np.abs((pts - origin) @ n0).max()) <= 3 * tol:
        return origin, n0  # já é plana
    rng = np.random.default_rng(0)
    best, best_in = None, 0
    for _ in range(300):
        i = rng.choice(len(pts), 3, replace=False)
        nn = np.cross(pts[i[1]] - pts[i[0]], pts[i[2]] - pts[i[0]])
        ln = np.linalg.norm(nn)
        if ln < 1e-9:
            continue
        nn /= ln
        inl = int((np.abs((pts - pts[i[0]]) @ nn) <= tol).sum())
        if inl > best_in:
            best, best_in = (pts[i[0]], nn), inl
    if best is None or best_in < 0.3 * len(pts):
        return origin, n0
    inl = np.abs((pts - best[0]) @ best[1]) <= tol
    c2, n2, _ = fit_plane(pts[inl])
    n2 = n2 if n2 @ n0 >= 0 else -n2
    n2 = n2 / np.linalg.norm(n2)

    cen = mesh.triangles_center
    rad = float(np.linalg.norm(pts - origin, axis=1).max())
    sel = ((labels == bd.a) | (labels == bd.b)) & (np.linalg.norm(cen - origin, axis=1) <= 1.3 * rad)
    lf, wf, cf = labels[sel], mesh.area_faces[sel], cen[sel]

    def violation(o, n):
        h = (cf - o) @ n
        return float(wf[(lf == bd.a) & (h < -tol)].sum() + wf[(lf == bd.b) & (h > tol)].sum())

    if violation(c2, n2) < 0.8 * violation(origin, n0):
        return c2, n2
    return origin, n0


def plan_slabs(mesh: trimesh.Trimesh, seg: Segmentation, manifold=None):
    """Lâminas planas para as fronteiras que são uma ligação plana.

    Devolve (lâminas, avisos, fronteiras que não servem para corte plano).
    """
    m = manifold if manifold is not None else to_manifold(mesh)
    labels = seg.labels
    notes = []
    slabs = []
    rejected = []
    edge = float(np.median(mesh.edges_unique_length))
    for bd in boundaries(mesh, labels):
        pts = mesh.vertices[bd.vertices]
        origin, normal, flat = fit_plane(pts)
        snapped = _snap_to_hint(seg, bd, origin, normal, pts, edge)
        if snapped is not None:
            origin, normal = snapped
        else:
            normal = _orient(mesh, labels, bd, origin, normal)
            origin, normal = _paint_plane(mesh, labels, bd, pts, origin, normal)
        cs, frame = local_section(m, origin, normal)
        inv = np.linalg.inv(frame)
        loop2d = (np.c_[pts, np.ones(len(pts))] @ inv.T)[:, :2]
        hull = hull_section(loop2d)
        hull_area = float(hull.area())
        if hull_area < 0.05:
            rejected.append(bd)
            continue
        regions = section_regions(cs)
        chosen = [r for r in regions if (r ^ hull).area() >= 0.5 * r.area()]
        if not chosen and regions:
            best = max(regions, key=lambda r: (r ^ hull).area())
            if (best ^ hull).area() >= 0.4 * hull_area and best.area() <= 3.0 * hull_area:
                chosen = [best]
        if not chosen:
            rejected.append(bd)  # não é um anel plano: segue a pintura (surface_cut)
            continue
        total = sum(r.area() for r in chosen)
        if total > 3.0 * hull_area and snapped is None:
            rejected.append(bd)
            continue
        fp = chosen[0]
        for r in chosen[1:]:
            fp = fp + r
        slabs.append(Slab(origin, normal, fp, bd.a, bd.b))
    return slabs, notes, rejected


def _cap_mask(comp: trimesh.Trimesh, slabs) -> np.ndarray:
    mask = np.zeros(len(comp.faces), bool)
    cen, fn = comp.triangles_center, comp.face_normals
    for s in slabs:
        n = np.asarray(s.normal, float) / np.linalg.norm(s.normal)
        mask |= (np.abs((cen - s.origin) @ n) < GAP) & (np.abs(fn @ n) > 0.99)
    return mask


def _transfer_labels(piece: trimesh.Trimesh, mesh: trimesh.Trimesh, labels: np.ndarray, tree, slabs) -> np.ndarray:
    """Cor de cada face de um pedaço já cortado pelas lâminas (pela face original mais próxima)."""
    _, idx = tree.query(piece.triangles_center)
    lab = labels[idx].copy()
    cen, fn = piece.triangles_center, piece.face_normals
    for s in slabs:
        n = np.asarray(s.normal, float) / np.linalg.norm(s.normal)
        cap = (np.abs((cen - s.origin) @ n) < GAP) & (np.abs(fn @ n) > 0.99)
        # a tampa do lado "a" aponta para "b" (-n) e vice-versa
        lab[cap & (fn @ n < 0)] = s.a
        lab[cap & (fn @ n > 0)] = s.b
    return lab


def _split_rest(mesh, seg, comps, slabs):
    tree = cKDTree(mesh.triangles_center)
    out, joints, notes = [], [], []
    stains, failed = set(), set()
    for piece in comps:
        lab = _transfer_labels(piece, mesh, seg.labels, tree, slabs)
        csr = face_adjacency_lists(piece)
        clean_specks(piece, lab, csr)
        bds = boundaries(piece, lab)
        if not bds:
            out.append(piece)
            continue
        sp = split_along_paint(piece, lab, np.vstack([bd.edges for bd in bds]))
        stains |= set(sp.stains)
        failed |= set(sp.failed)
        ms = [to_manifold(p) for p in sp.pieces]
        if len(sp.pieces) > 1 and all(x.status().name == "NoError" and not x.is_empty() for x in ms):
            out += [to_trimesh(c) for x in ms for c in x.decompose() if c.volume() > 1e-6]
            joints += sp.joints
        else:
            out.append(piece)
            if len(sp.pieces) > 1:
                failed |= {tuple(sorted((bd.a, bd.b))) for bd in bds}
    name = lambda i: seg.parts[i].name  # noqa: E731
    for a, b in sorted(failed):
        notes.append(f"Não foi possível seguir a fronteira entre {name(a)} e {name(b)}; confira a pintura ali.")
    for a, b in sorted(stains - failed):
        notes.append(f"Uma mancha de {name(a)} sobre {name(b)} (ou o contrário) não envolve nenhuma ligação; "
                     "ali não foi cortado.")
    # junta as aberturas do mesmo par de cores numa ligação só
    merged = {}
    for j in joints:
        k = tuple(sorted((j.a, j.b)))
        n = j.normal if j.a == k[0] else -j.normal
        if k in merged:
            o, nn, ar = merged[k]
            merged[k] = (o + j.origin * j.area, nn + n * j.area, ar + j.area)
        else:
            merged[k] = (j.origin * j.area, n * j.area, j.area)
    out_joints = []
    for (a, b), (o, nn, ar) in merged.items():
        if np.linalg.norm(nn) < 1e-9:
            continue
        out_joints.append(SurfaceJoint(a, b, o / ar, nn / np.linalg.norm(nn), ar))
        notes.append(f"{name(a)} e {name(b)}: a ligação não é plana (ex.: cabelo encostado no corpo), então o "
                     "corte seguiu exatamente a sua pintura.")
    return out, out_joints, notes


def _rectify_pair(mesh, labels, m_full, a, b, mesh_a, mesh_b):
    """Endireita a ligação entre as peças ``a`` e ``b`` que foram separadas pela pintura.

    Acha o plano que melhor representa a fronteira pintada e, numa faixa fina em volta dele e
    só no miolo da seção, redistribui o material: acima do plano vai para ``a``, abaixo para
    ``b``. Resultado: contato plano e liso (aceita encaixe); a pintura só muda dentro da faixa.
    Devolve (malha_a, malha_b, plano) ou None se não der com segurança."""
    bds = [bd for bd in boundaries(mesh, labels) if {bd.a, bd.b} == {a, b}]
    if not bds:
        return None
    bd0 = bds[0] if bds[0].a == a else Boundary(a, b, bds[0].vertices, bds[0].edges)
    pts = mesh.vertices[np.unique(np.concatenate([bd.vertices for bd in bds]))]
    if len(pts) < 12:
        return None
    origin, normal, _ = fit_plane(pts)
    normal = _orient(mesh, labels, bd0, origin, normal)
    origin, normal = _paint_plane(mesh, labels, bd0, pts, origin, normal)
    n = normal / np.linalg.norm(normal)
    edge = float(np.median(mesh.edges_unique_length))
    cs, frame = local_section(m_full, origin, n)
    inv = np.linalg.inv(frame)
    loc = np.c_[pts, np.ones(len(pts))] @ inv.T
    hull = hull_section(loc[:, :2])
    if hull.area() < 0.05:
        return None
    regions = [r for r in section_regions(cs) if (r ^ hull).area() > 0.2 * r.area()]
    if not regions:
        return None
    fp = regions[0]
    for r in regions[1:]:
        fp = fp + r
    fp = fp ^ hull.offset(2 * edge, mf.JoinType.Round)
    opened = _without_thin_flaps(Slab(origin, n, fp))
    if opened is not None:
        fp = opened.footprint
    if fp.area() < 0.3 * hull.area():
        return None
    # faixa: toda a fronteira que cai no miolo precisa ficar dentro dela (senão sobram lascas)
    from matplotlib.path import Path
    grown = fp.offset(3 * edge, mf.JoinType.Round)
    inside = np.zeros(len(loc), bool)
    for poly in grown.to_polygons():
        if len(poly) >= 3:
            inside ^= Path(np.asarray(poly)).contains_points(loc[:, :2])
    if inside.sum() < 6:
        return None
    d = float(np.abs(loc[inside, 2]).max()) + 2 * edge
    if d > 0.4 * np.sqrt(fp.area()):
        return None  # a pintura sobe e desce demais: endireitar mudaria muito a cor
    up = apply(mf.Manifold.extrude(fp, d), frame)
    down = apply(mf.Manifold.extrude(fp, d).translate((0, 0, -d)), frame)
    try:
        A, B = to_manifold(mesh_a), to_manifold(mesh_b)
        if A.status().name != "NoError" or B.status().name != "NoError":
            return None
        U = A + B
        band = up + down
        A2 = (A - band) + (U ^ up)
        B2 = (B - band) + (U ^ down)
    except Exception:  # noqa: BLE001
        return None
    if A2.is_empty() or B2.is_empty():
        return None
    va, vb = A.volume() + B.volume(), A2.volume() + B2.volume()
    if abs(va - vb) > 0.005 * va + 1e-6:
        return None
    big = lambda x: [c for c in x.decompose() if c.volume() > 1e-3 * va]  # noqa: E731
    if len(big(A2)) > len(big(A)) or len(big(B2)) > len(big(B)):
        return None  # criaria pedaço solto
    ta, tb = to_trimesh(A2), to_trimesh(B2)
    if not (ta.is_watertight and tb.is_watertight):
        return None
    return ta, tb, {"origem": [float(x) for x in origin], "normal": [float(x) for x in n]}


def _without_thin_flaps(sl: Slab) -> Slab | None:
    """A mesma lâmina sem as partes finas grudadas na seção (abas, babados): abertura morfológica."""
    fp = sl.footprint
    area = float(fp.area())
    if area <= 0:
        return None
    r = float(np.sqrt(area / np.pi))
    for k in (0.12, 0.2, 0.3):
        d = k * r
        opened = fp.offset(-d, mf.JoinType.Round).offset(d, mf.JoinType.Round)
        regs = [x for x in opened.decompose() if x.area() > 0.05 * area]
        if not regs:
            return None
        main = max(regs, key=lambda x: x.area())
        if main.area() < 0.3 * area:
            return None
        if main.area() < 0.97 * area:  # tirou alguma coisa: usa esta
            return Slab(sl.origin, sl.normal, main, sl.a, sl.b)
    return None


def _slabs_against_paint(mesh, labels, comps, slabs, tree=None) -> set[int]:
    """Índices das lâminas que deixam área pintada de uma cor no pedaço da outra, longe do plano.

    Uma pintura à mão nunca coincide com o plano: a diferença de até algumas fileiras de
    triângulos junto ao corte é normal. Só conta o que fica bem longe do plano."""
    if not slabs:
        return set()
    tree = tree if tree is not None else cKDTree(mesh.triangles_center)
    edge = float(np.median(mesh.edges_unique_length))
    far = float(np.percentile(mesh.edges_unique_length, 99)) * 1.5
    tol = max(3.0 * edge, 0.5)
    label_area = np.bincount(np.maximum(labels, 0), weights=mesh.area_faces)
    bad: set[int] = set()
    for comp in comps:
        dist, idx = tree.query(comp.triangles_center)
        lab = labels[idx]
        w = comp.area_faces.copy()
        w[_cap_mask(comp, slabs) | (dist > far)] = 0.0
        votes = np.bincount(np.maximum(lab, 0), weights=w)
        if votes.sum() <= 0:
            continue
        win = int(votes.argmax())
        cen = comp.triangles_center
        for i, sl in enumerate(slabs):
            if win not in (sl.a, sl.b):
                continue
            other = sl.b if sl.a == win else sl.a
            wrong = (lab == other) & (w > 0)
            if not wrong.any():
                continue
            n = np.asarray(sl.normal, float) / np.linalg.norm(sl.normal)
            away = np.abs((cen[wrong] - sl.origin) @ n) > tol
            area = float(comp.area_faces[wrong][away].sum())
            if float(comp.area_faces[wrong].sum()) > 0.5 * label_area[other]:
                continue  # as duas cores continuam juntas aqui: a separação pela pintura resolve
            # pintura (até um retoque de pincel) que o plano passaria para a outra peça
            if area > max(0.01 * min(votes[win], label_area[other]), 25 * edge * edge):
                bad.add(i)
    return bad


def split_by_labels(mesh: trimesh.Trimesh, seg: Segmentation) -> SplitResult:
    """Separa a malha conforme as cores (pesado: rodar em segundo plano)."""
    seg = seg.copy()
    csr = face_adjacency_lists(mesh)
    fill_unassigned(seg.labels, csr)
    clean_specks(mesh, seg.labels, csr)
    m = to_manifold(mesh)
    if m.status().name != "NoError" or m.is_empty():
        raise CutError("A malha não é um sólido fechado. Corrija a malha antes de separar.", needs_repair=True)
    slabs, notes, rejected = plan_slabs(mesh, seg, m)
    comps = cut_with_slabs(m, slabs)
    # o corte plano nunca pode mudar a cor pintada: se a lâmina leva para o outro lado um pedaço
    # que foi pintado da outra cor (ex.: abas do paletó sobre a calça), essa ligação segue a pintura
    ctree = cKDTree(mesh.triangles_center)
    bad = _slabs_against_paint(mesh, seg.labels, comps, slabs, ctree)
    if bad:
        pairs = {frozenset((slabs[i].a, slabs[i].b)) for i in bad}
        rejected += [bd for bd in boundaries(mesh, seg.labels) if frozenset((bd.a, bd.b)) in pairs]
        # 1ª tentativa: corte plano só no "miolo" da ligação, sem as abas finas da outra cor
        # (o resto segue a pintura). Assim a ligação continua plana e aceita encaixe.
        trial = []
        for i, sl in enumerate(slabs):
            if i in bad:
                sl = _without_thin_flaps(sl)
                if sl is None:
                    continue
            trial.append(sl)
        comps_t = cut_with_slabs(m, trial)
        still = _slabs_against_paint(mesh, seg.labels, comps_t, trial, ctree)
        if still:  # nem assim: essas ligações seguem só a pintura
            trial = [sl for i, sl in enumerate(trial) if i not in still]
            comps_t = cut_with_slabs(m, trial)
        slabs, comps = trial, comps_t
    surface_joints = []
    if rejected:
        # Ligações que não são planas (cabelo encostado no corpo, pés afundados na base...):
        # depois das lâminas, cada pedaço que ainda mistura cores é aberto seguindo
        # exatamente a pintura (ver surface_cut.py).
        comps, surface_joints, more = _split_rest(mesh, seg, comps, slabs)
        notes += more
    # cada pedaço vai para a cor que mais aparece nele (por área)
    tree = ctree
    far = float(np.percentile(mesh.edges_unique_length, 99)) * 1.5
    by_label: dict[int, list] = {}
    mixed = set()
    for comp in comps:
        dist, idx = tree.query(comp.triangles_center)
        lab = seg.labels[idx]
        w = comp.area_faces.copy()
        w[_cap_mask(comp, slabs)] = 0.0  # tampas do corte não votam
        w[dist > far] = 0.0  # tampas do corte pela pintura (longe da superfície original)
        if w.sum() <= 0:
            w = comp.area_faces.copy()
        votes = np.bincount(lab, weights=w, minlength=len(seg.parts))
        order = np.argsort(votes)[::-1]
        win = int(order[0])
        if len(order) > 1 and votes[order[1]] > 0.15 * votes.sum():
            mixed.add(tuple(sorted((win, int(order[1])))))
        by_label.setdefault(win, []).append(comp)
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
    # ligações que seguiram a pintura: no miolo, troca a tampa serrilhada por um plano liso
    rect_joints = []
    if surface_joints:
        slab_pairs = {frozenset((s.a, s.b)) for s in slabs}
        pos = {li: k for k, li in enumerate(li for li in range(len(seg.parts)) if li in by_label)}
        done = set()
        for j in surface_joints:
            pair = frozenset((j.a, j.b))
            if pair in slab_pairs or pair in done or j.a not in pos or j.b not in pos:
                continue
            done.add(pair)
            ka, kb = pos[j.a], pos[j.b]
            got = _rectify_pair(mesh, seg.labels, m, j.a, j.b, pieces[ka][1], pieces[kb][1])
            if got is None:
                continue
            ma, mb, plane = got
            pieces[ka] = (pieces[ka][0], ma, pieces[ka][2])
            pieces[kb] = (pieces[kb][0], mb, pieces[kb][2])
            rect_joints.append((j.a, j.b, plane))
        if rect_joints:
            fixed = {frozenset((a, b)) for a, b, _ in rect_joints}
            surface_joints = [j for j in surface_joints if frozenset((j.a, j.b)) not in fixed]
            notes = [n for n in notes if not any(
                n.startswith(f"{seg.parts[a].name} e {seg.parts[b].name}: a ligação não é plana") or
                n.startswith(f"{seg.parts[b].name} e {seg.parts[a].name}: a ligação não é plana")
                for a, b, _ in rect_joints)]
            for a, b, _ in rect_joints:
                notes.append(f"{seg.parts[a].name} e {seg.parts[b].name}: a pintura não era reta; no miolo da "
                             "ligação o corte foi alinhado num plano liso (aceita encaixe) e só a borda segue a "
                             "pintura.")
    missing = [p.name for i, p in enumerate(seg.parts) if i not in by_label and (seg.labels == i).any()]
    if missing:
        notes.append("Não viraram peça separada: " + ", ".join(missing) + ".")
    names = {i: seg.parts[i].name for i in by_label}
    joints = []
    for s in slabs:
        if s.a in names and s.b in names and s.a != s.b:
            n = np.asarray(s.normal, float) / np.linalg.norm(s.normal)
            same = any({a, b} == {names[s.a], names[s.b]}
                       and abs(float(n @ np.asarray(pl["normal"]))) > 0.98
                       and abs(float((np.asarray(pl["origem"]) - s.origin) @ n)) < 1.0
                       for a, b, pl in joints)
            if not same:  # dois pés na mesma base, no mesmo plano: uma ligação só
                joints.append((names[s.a], names[s.b], s.to_dict()))
    for a, b, plane in rect_joints:
        if a in names and b in names:
            joints.append((names[a], names[b], plane))
    for j in surface_joints:
        if j.a in names and j.b in names and j.a != j.b:
            # já existe uma ligação plana entre as mesmas peças: ela é a que recebe encaixe;
            # o resto seguiu a pintura (abas, cabelo) e não precisa aparecer como outra ligação
            dup = any({s.a, s.b} == {j.a, j.b} for s in slabs)
            if not dup:
                joints.append((names[j.a], names[j.b], j.to_dict()))
    vol = abs(mesh.volume)
    total = sum(abs(p.volume) for _, p, _ in pieces)
    checks = [
        Check("Peças fechadas", all(p.is_watertight for _, p, _ in pieces), "prontas para o fatiador"),
        Check("Volume preservado", abs(total - vol) <= 0.01 * vol + 1e-6,
              f"{total / 1000:.2f} de {vol / 1000:.2f} cm³"),
        Check("Mais de uma peça", len(pieces) >= 2, f"{len(pieces)} peças"),
    ]
    return SplitResult(pieces, joints, notes, checks, slabs)
