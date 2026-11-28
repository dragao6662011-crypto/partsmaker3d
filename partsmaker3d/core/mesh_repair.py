"""Correção automática de malhas.

Toda correção trabalha numa CÓPIA da malha. O original fica preservado no
projeto e a operação pode ser desfeita.

Cada etapa só remove o que não contribui para a forma (faces sem área,
duplicadas, vértices sem uso) ou acrescenta o mínimo necessário (tampas em
buracos). Nunca reduz a resolução do modelo.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import trimesh

from .mesh_validation import (
    DEGENERATE_AREA,
    SMALL_FRAGMENT_RATIO,
    MeshReport,
    analyze_mesh,
    boundary_loops,
    component_labels,
    fragment_mask,
    mesh_volume,
)

log = logging.getLogger(__name__)


@dataclass
class RepairOptions:
    merge_vertices: bool = True
    remove_degenerate: bool = True
    remove_duplicates: bool = True
    fix_normals: bool = True
    remove_fins: bool = True
    fill_holes: bool = True
    max_hole_edges: int = 300
    remove_small_fragments: bool = False
    fragment_ratio: float = SMALL_FRAGMENT_RATIO


@dataclass
class RepairResult:
    mesh: trimesh.Trimesh
    before: MeshReport
    after: MeshReport
    actions: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.actions)


def _rebuild(vertices, faces) -> trimesh.Trimesh:
    return trimesh.Trimesh(vertices=vertices, faces=faces, process=False, validate=False)


def fill_hole_loops(mesh: trimesh.Trimesh, max_edges: int) -> tuple[trimesh.Trimesh, int, int, int]:
    """Fecha buracos com até ``max_edges`` arestas de contorno.

    Cada buraco recebe uma tampa em leque a partir do centro do contorno.
    As faces novas são orientadas no sentido oposto ao da aresta de borda
    vizinha, para manter a orientação da malha consistente.
    Retorna (malha, fechados, grandes_restantes, ignorados_por_seguranca).
    """
    loops = boundary_loops(mesh)
    if not loops:
        return mesh, 0, 0, 0
    existing = {tuple(f) for f in np.sort(mesh.faces, axis=1).tolist()}
    verts = [np.asarray(mesh.vertices)]
    new_faces = []
    next_index = len(mesh.vertices)
    filled = large = skipped = 0
    for loop in loops:
        if len(loop) > max_edges:
            large += 1
            continue
        if len(loop) == 3:
            a, b, c = (int(x) for x in loop)
            if tuple(sorted((a, b, c))) in existing:
                skipped += 1  # a tampa duplicaria uma face existente
                continue
            new_faces.append([c, b, a])
        else:
            center = mesh.vertices[loop].mean(axis=0)
            verts.append(center[None, :])
            ci = next_index
            next_index += 1
            for i in range(len(loop)):
                a = loop[i]
                b = loop[(i + 1) % len(loop)]
                new_faces.append([b, a, ci])
        filled += 1
    if not new_faces:
        return mesh, 0, large, skipped
    vertices = np.vstack(verts)
    faces = np.vstack([mesh.faces, np.asarray(new_faces, dtype=np.int64)])
    return _rebuild(vertices, faces), filled, large, skipped


def remove_fins(mesh: trimesh.Trimesh, max_rounds: int = 20) -> tuple[trimesh.Trimesh, int]:
    """Tira "aletas": faces soltas penduradas numa aresta que já tem duas faces (aresta
    não-manifold com borda solta). São sobras comuns de modelos de IA e de malhas unidas."""
    from .mesh_validation import _edge_keys
    removed = 0
    for _ in range(max_rounds):
        F = np.asarray(mesh.faces)
        keys = _edge_keys(F, len(mesh.vertices))
        _, inv, counts = np.unique(keys, return_inverse=True, return_counts=True)
        per_face = counts[inv].reshape(-1, 3)
        bad = (per_face > 2).any(axis=1) & (per_face == 1).any(axis=1)
        if not bad.any():
            break
        removed += int(bad.sum())
        mesh = _rebuild(mesh.vertices, F[~bad])
    return mesh, removed


def _rebuild_nonmanifold_spots(mesh: trimesh.Trimesh, max_edges: int, limit: int = 500):
    from .mesh_validation import _edge_keys
    F = np.asarray(mesh.faces)
    keys = _edge_keys(F, len(mesh.vertices))
    _, inv, counts = np.unique(keys, return_inverse=True, return_counts=True)
    per_face = counts[inv].reshape(-1, 3)
    nm_edges = int((counts > 2).sum())
    if nm_edges == 0 or nm_edges > limit:
        return mesh, 0, 0
    bad = (per_face > 2).any(axis=1)
    trial = _rebuild(mesh.vertices, F[~bad])
    trial, _ = remove_fins(trial)
    trial, filled, _large, _skipped = fill_hole_loops(trial, max_edges)
    # só aceita se ficou melhor (menos arestas soltas e não-manifold)
    from .mesh_validation import edge_use_counts
    before = edge_use_counts(mesh)
    after = edge_use_counts(trial)
    if (after != 2).sum() >= (before != 2).sum():
        return mesh, 0, 0
    return trial, nm_edges, filled


def remove_small_components(mesh: trimesh.Trimesh, ratio: float) -> tuple[trimesh.Trimesh, int]:
    labels = component_labels(mesh)
    small = fragment_mask(mesh, labels, ratio)
    if small.all():  # nunca apagar tudo
        small[np.argmax(np.bincount(labels))] = False
    removed = int(small.sum())
    if removed == 0:
        return mesh, 0
    out = _rebuild(mesh.vertices.copy(), mesh.faces[~small[labels]])
    out.remove_unreferenced_vertices()
    return out, removed


def repair_mesh(mesh: trimesh.Trimesh, options: RepairOptions | None = None, name: str = "",
                before: MeshReport | None = None) -> RepairResult:
    """``before``: relatório já calculado desta mesma malha (evita analisar duas vezes)."""
    opts = options or RepairOptions()
    if before is None or before.faces != len(mesh.faces) or before.vertices != len(mesh.vertices):
        before = analyze_mesh(mesh, name)
    work = _rebuild(np.asarray(mesh.vertices, dtype=np.float64).copy(), np.asarray(mesh.faces).copy())
    actions: list[str] = []

    if before.nonfinite:
        good = np.isfinite(work.vertices).all(axis=1)
        mask = good[work.faces].all(axis=1)
        work = _rebuild(work.vertices, work.faces[mask])
        actions.append(f"Removidas {int((~mask).sum())} face(s) com coordenadas inválidas")

    if opts.merge_vertices:
        n = len(work.vertices)
        work.merge_vertices()
        if len(work.vertices) != n:
            actions.append(f"Unidos {n - len(work.vertices)} vértice(s) coincidentes (forma inalterada)")

    if opts.remove_degenerate:
        areas = work.area_faces
        mask = np.isfinite(areas) & (areas > DEGENERATE_AREA)
        # também descarta triângulos com índices repetidos
        f = work.faces
        mask &= (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
        if (~mask).any():
            work = _rebuild(work.vertices, work.faces[mask])
            actions.append(f"Removidas {int((~mask).sum())} face(s) degenerada(s)")

    if opts.remove_duplicates:
        uniq = trimesh.grouping.unique_rows(np.sort(work.faces, axis=1))[0]
        if len(uniq) != len(work.faces):
            removed = len(work.faces) - len(uniq)
            work = _rebuild(work.vertices, work.faces[np.sort(uniq)])
            actions.append(f"Removidas {removed} face(s) duplicada(s)")

    if opts.remove_small_fragments:
        work, removed = remove_small_components(work, opts.fragment_ratio)
        if removed:
            actions.append(f"Removidos {removed} fragmento(s) solto(s) minúsculo(s)")

    if opts.remove_fins:
        work, fins = remove_fins(work)
        if fins:
            actions.append(f"Removidas {fins} face(s) solta(s) presa(s) em arestas com mais de duas faces "
                           "(geometria não-manifold)")

    if opts.fill_holes:
        work, filled, large, skipped = fill_hole_loops(work, opts.max_hole_edges)
        if filled:
            actions.append(f"Fechados {filled} buraco(s)")
        if large:
            actions.append(
                f"{large} buraco(s) grande(s) não fechado(s) automaticamente "
                f"(mais de {opts.max_hole_edges} arestas)"
            )
        if skipped:
            actions.append(f"{skipped} buraco(s) com formato irregular não fechado(s) por segurança")

    if opts.remove_fins and opts.fill_holes:
        # o que restou de não-manifold (poucas arestas): tira as faces em volta e fecha o buraco
        work, n_nm, n_filled = _rebuild_nonmanifold_spots(work, opts.max_hole_edges)
        if n_nm:
            actions.append(f"Refeita a superfície em {n_nm} ponto(s) não-manifold ({n_filled} buraco(s) fechado(s))")

    if opts.fix_normals:
        was_consistent = bool(work.is_winding_consistent)
        closed = bool(work.is_watertight)
        vol_before = mesh_volume(work) if closed and was_consistent else None
        if not was_consistent:  # já consistente: nada a reorientar (caro em malhas grandes)
            trimesh.repair.fix_winding(work)
        if work.is_watertight and work.is_winding_consistent and mesh_volume(work) < 0:
            trimesh.repair.fix_inversion(work)
            actions.append("Normais invertidas corrigidas (malha estava do avesso)")
        elif not was_consistent and work.is_winding_consistent:
            actions.append("Orientação das faces (normais) tornada consistente")
        elif vol_before is not None and vol_before < 0:
            actions.append("Normais invertidas corrigidas")

    n = len(work.vertices)
    work.remove_unreferenced_vertices()
    if len(work.vertices) != n and before.unreferenced_vertices:
        actions.append(f"Removidos {n - len(work.vertices)} vértice(s) sem uso")

    log.info("Reparo de '%s': %s", name, "; ".join(actions) or "nada a corrigir")
    if not actions:
        work = mesh  # nada mudou: reaproveita a malha original (e o relatório)
        after = before
    else:
        after = analyze_mesh(work, name)
    return RepairResult(mesh=work, before=before, after=after, actions=actions)
