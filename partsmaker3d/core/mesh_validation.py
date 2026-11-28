"""Análise de integridade de malhas.

Produz um relatório em linguagem simples, pensado para quem não conhece
fatiadores, com a lista de problemas encontrados e o que cada um significa
para a impressão.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import trimesh
from trimesh import grouping

ERROR = "erro"
WARNING = "aviso"
INFO = "info"

DEGENERATE_AREA = 1e-12
SMALL_FRAGMENT_RATIO = 0.03  # componente menor que 3% do tamanho (diagonal) do modelo


@dataclass
class Issue:
    code: str
    severity: str
    title: str
    detail: str
    count: int = 0
    fixable: bool = True


@dataclass
class MeshReport:
    name: str = ""
    vertices: int = 0
    faces: int = 0
    watertight: bool = False
    winding_consistent: bool = False
    volume: float | None = None
    area: float = 0.0
    extents: np.ndarray = field(default_factory=lambda: np.zeros(3))
    components: int = 0
    small_fragments: int = 0
    holes: int = 0
    hole_sizes: list[int] = field(default_factory=list)
    boundary_edges: int = 0
    nonmanifold_edges: int = 0
    degenerate_faces: int = 0
    duplicate_faces: int = 0
    unreferenced_vertices: int = 0
    nonfinite: bool = False
    inverted: bool = False
    issues: list[Issue] = field(default_factory=list)

    @property
    def problems(self) -> list[Issue]:
        return [i for i in self.issues if i.severity in (ERROR, WARNING)]

    @property
    def problem_count(self) -> int:
        return len(self.problems)

    @property
    def printable(self) -> bool:
        """Pronta para o fatiador: fechada, consistente e com volume positivo."""
        return (
            self.watertight
            and self.winding_consistent
            and not self.inverted
            and self.nonmanifold_edges == 0
            and not self.nonfinite
            and self.faces > 0
        )

    @property
    def status_text(self) -> str:
        if self.faces == 0:
            return "Vazia"
        if self.printable and not self.problems:
            return "Pronta para impressão"
        if self.printable:
            return "Fechada, com avisos"
        return "Precisa de correção"


def boundary_loops(mesh: trimesh.Trimesh) -> list[np.ndarray]:
    """Laços de borda ordenados (cada laço é um buraco), arestas no sentido das faces."""
    if len(mesh.faces) == 0 or not (edge_use_counts(mesh) == 1).any():
        return []  # fechada: nenhum laço (caminho rápido)
    groups = grouping.group_rows(mesh.edges_sorted, require_count=1)
    if len(groups) == 0:
        return []
    directed = mesh.edges[groups]  # sentido em que a aresta aparece na face
    nxt: dict[int, list[int]] = {}
    for a, b in directed:
        nxt.setdefault(int(a), []).append(int(b))
    loops: list[np.ndarray] = []
    used: set[tuple[int, int]] = set()
    for a0, b0 in directed:
        a0, b0 = int(a0), int(b0)
        if (a0, b0) in used:
            continue
        loop = [a0]
        used.add((a0, b0))
        cur = b0
        ok = True
        guard = 0
        while cur != a0:
            guard += 1
            if guard > len(directed) + 1:
                ok = False
                break
            loop.append(cur)
            cand = [c for c in nxt.get(cur, []) if (cur, c) not in used]
            if not cand:
                ok = False
                break
            used.add((cur, cand[0]))
            cur = cand[0]
        if ok and len(loop) >= 3:
            loops.extend(_split_pinched(loop))
    return loops


def _split_pinched(loop: list[int]) -> list[np.ndarray]:
    """Divide um contorno que passa duas vezes pelo mesmo vértice em contornos simples."""
    out: list[np.ndarray] = []
    stack: list[int] = []
    pos: dict[int, int] = {}
    for v in loop:
        if v in pos:
            start = pos[v]
            sub = stack[start:]
            if len(sub) >= 3:
                out.append(np.array(sub, dtype=np.int64))
            for u in sub[1:]:
                pos.pop(u, None)
            del stack[start + 1:]
        else:
            pos[v] = len(stack)
            stack.append(v)
    if len(stack) >= 3:
        out.append(np.array(stack, dtype=np.int64))
    return out


def _edge_keys(faces: np.ndarray, n_vertices: int) -> np.ndarray:
    """Uma chave inteira por aresta de face (3 por face, na ordem f0f1, f1f2, f2f0), igual
    para as duas faces que compartilham a aresta. Bem mais rápido que comparar linhas."""
    f = np.asarray(faces, dtype=np.int64)
    a = f[:, [0, 1, 2]].ravel()
    b = f[:, [1, 2, 0]].ravel()
    return np.minimum(a, b) * np.int64(max(n_vertices, 1)) + np.maximum(a, b)


def edge_use_counts(mesh: trimesh.Trimesh) -> np.ndarray:
    """Quantas faces usam cada aresta distinta."""
    keys = np.sort(_edge_keys(mesh.faces, len(mesh.vertices)))
    if len(keys) == 0:
        return np.zeros(0, dtype=np.int64)
    starts = np.r_[0, np.nonzero(np.diff(keys))[0] + 1]
    return np.diff(np.r_[starts, len(keys)])


def component_labels(mesh: trimesh.Trimesh) -> np.ndarray:
    """Rótulo de componente por face: faces ligadas por arestas compartilhadas."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n = len(mesh.faces)
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    keys = _edge_keys(mesh.faces, len(mesh.vertices))
    order = np.argsort(keys, kind="stable")
    same = keys[order[1:]] == keys[order[:-1]]
    fa = order[:-1][same] // 3
    fb = order[1:][same] // 3
    g = coo_matrix((np.ones(len(fa), dtype=np.int8), (fa, fb)), shape=(n, n))
    _, labels = connected_components(g, directed=False)
    # numeração estável: na ordem da primeira face de cada componente
    _, first = np.unique(labels, return_index=True)
    remap = np.empty(len(first), dtype=np.int64)
    remap[np.argsort(np.argsort(first))] = np.arange(len(first))
    return remap[labels]


def fragment_mask(mesh: trimesh.Trimesh, labels: np.ndarray, ratio: float = SMALL_FRAGMENT_RATIO) -> np.ndarray:
    """Para cada componente, True se for um fragmento minúsculo (sujeira)."""
    count = int(labels.max()) + 1 if len(labels) else 0
    if count <= 1:
        return np.zeros(count, dtype=bool)
    total = float(np.linalg.norm(mesh.extents))
    order = np.argsort(labels, kind="stable")
    pts = np.asarray(mesh.vertices)[np.asarray(mesh.faces)[order]]  # (F, 3, 3)
    lo_f, hi_f = pts.min(axis=1), pts.max(axis=1)
    starts = np.r_[0, np.nonzero(np.diff(labels[order]))[0] + 1]
    lo = np.minimum.reduceat(lo_f, starts, axis=0)
    hi = np.maximum.reduceat(hi_f, starts, axis=0)
    return np.linalg.norm(hi - lo, axis=1) < ratio * total


def mesh_volume(mesh: trimesh.Trimesh) -> float:
    """Volume com sinal (só a soma dos tetraedros; mais leve que mass_properties)."""
    t = np.asarray(mesh.vertices)[np.asarray(mesh.faces)]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)


def component_stats(mesh: trimesh.Trimesh) -> tuple[int, int]:
    labels = component_labels(mesh)
    count = int(labels.max()) + 1
    return count, int(fragment_mask(mesh, labels).sum()) if count > 1 else 0


def analyze_mesh(mesh: trimesh.Trimesh, name: str = "") -> MeshReport:
    r = MeshReport(name=name)
    r.vertices = int(len(mesh.vertices))
    r.faces = int(len(mesh.faces))
    if r.faces == 0:
        r.issues.append(Issue("empty", ERROR, "Malha vazia", "A peça não tem faces.", fixable=False))
        return r

    r.nonfinite = not bool(np.isfinite(mesh.vertices).all())
    if r.nonfinite:
        r.issues.append(Issue(
            "nonfinite", ERROR, "Coordenadas inválidas",
            "Há vértices com valores inválidos (NaN/infinito). O arquivo pode estar corrompido.",
            fixable=True,
        ))

    r.extents = mesh.extents.copy()
    r.area = float(mesh.area)

    # Arestas: borda (usadas 1 vez) e não-manifold (usadas 3+ vezes).
    counts = edge_use_counts(mesh)
    r.boundary_edges = int((counts == 1).sum())
    r.nonmanifold_edges = int((counts > 2).sum())
    r.watertight = r.boundary_edges == 0 and r.nonmanifold_edges == 0

    loops = boundary_loops(mesh) if r.boundary_edges else []
    r.holes = len(loops)
    r.hole_sizes = sorted((len(lp) for lp in loops), reverse=True)

    areas = mesh.area_faces
    r.degenerate_faces = int((~np.isfinite(areas) | (areas <= DEGENERATE_AREA)).sum())
    r.duplicate_faces = int(r.faces - len(grouping.unique_rows(np.sort(mesh.faces, axis=1))[0]))
    referenced = np.zeros(r.vertices, dtype=bool)
    referenced[mesh.faces.ravel()] = True
    r.unreferenced_vertices = int((~referenced).sum())

    try:
        r.winding_consistent = bool(mesh.is_winding_consistent)
    except Exception:  # noqa: BLE001
        r.winding_consistent = False

    # Componentes conectados (por arestas compartilhadas), ignorando faces repetidas.
    try:
        r.components, r.small_fragments = component_stats(mesh)
    except Exception:  # noqa: BLE001
        r.components = 1

    if r.watertight and r.winding_consistent:
        r.volume = mesh_volume(mesh)
        r.inverted = r.volume < 0

    _build_issues(r)
    return r


def _build_issues(r: MeshReport) -> None:
    add = r.issues.append
    if r.holes:
        biggest = r.hole_sizes[0] if r.hole_sizes else 0
        add(Issue(
            "holes", ERROR, f"{r.holes} buraco(s) na superfície",
            "A malha não é fechada. O fatiador pode preencher errado ou falhar. "
            f"Maior buraco: {biggest} arestas de contorno.",
            count=r.holes,
        ))
    elif r.boundary_edges:
        add(Issue(
            "open", ERROR, "Superfície aberta",
            f"{r.boundary_edges} arestas de borda soltas (contorno irregular).",
            count=r.boundary_edges,
        ))
    if r.nonmanifold_edges:
        add(Issue(
            "nonmanifold", ERROR, "Geometria não-manifold",
            f"{r.nonmanifold_edges} aresta(s) compartilhadas por mais de duas faces. "
            "Isso confunde o fatiador e impede cortes e encaixes.",
            count=r.nonmanifold_edges,
        ))
    if r.inverted:
        add(Issue(
            "inverted", ERROR, "Normais invertidas",
            "A malha está “do avesso” (dentro para fora).",
        ))
    elif not r.winding_consistent:
        add(Issue(
            "winding", WARNING, "Normais inconsistentes",
            "Algumas faces apontam para dentro e outras para fora.",
        ))
    if r.degenerate_faces:
        add(Issue(
            "degenerate", WARNING, f"{r.degenerate_faces} face(s) degenerada(s)",
            "Faces sem área (achatadas em uma linha ou ponto). Podem ser removidas sem mudar a forma.",
            count=r.degenerate_faces,
        ))
    if r.duplicate_faces:
        add(Issue(
            "duplicate", WARNING, f"{r.duplicate_faces} face(s) duplicada(s)",
            "Faces repetidas uma sobre a outra.",
            count=r.duplicate_faces,
        ))
    if r.small_fragments:
        add(Issue(
            "fragments", WARNING, f"{r.small_fragments} fragmento(s) solto(s) minúsculo(s)",
            "Pedaços muito pequenos separados do modelo, comuns em modelos de IA. "
            "Normalmente são sujeira e podem ser removidos.",
            count=r.small_fragments,
        ))
    if r.unreferenced_vertices:
        add(Issue(
            "unreferenced", INFO, f"{r.unreferenced_vertices} vértice(s) sem uso",
            "Pontos que não pertencem a nenhuma face. Não afetam a impressão.",
            count=r.unreferenced_vertices,
        ))
    if r.components > 1:
        add(Issue(
            "components", INFO, f"{r.components} componentes desconectados",
            "O arquivo tem partes que não estão ligadas entre si. "
            "Você pode separá-las em peças com “Separar componentes”.",
            count=r.components, fixable=False,
        ))


def analyze_parts(parts) -> list[MeshReport]:
    return [analyze_mesh(p.mesh, p.name) for p in parts]


def total_problems(reports: list[MeshReport]) -> int:
    return sum(r.problem_count for r in reports)
