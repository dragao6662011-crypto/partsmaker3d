"""Identificação automática das partes de um personagem (sem IA, por geometria).

Funciona com qualquer personagem de pé (Funko, boneco, figura), mas nada é
assumido: cada parte só é proposta se aparecer com clareza, e o motivo de cada
ausência vira um aviso. O resultado é uma PINTURA (uma cor por parte) que o
usuário confere e corrige com o pincel antes de cortar.

Regras (Z para cima, personagem olhando para -Y; direita/esquerda do personagem):
* Acessórios: partes já soltas do corpo no arquivo.
* Base: fatias de baixo bem mais largas que o que vem logo acima (os pés).
* Cabeça: a seção central mais fina entre cabeça e tronco (pescoço). O corte é
  só na seção do pescoço: o cabelo que desce ao lado continua na cabeça.
* Pernas: onde a fatia deixa de ter duas regiões centrais (virilha); corte logo abaixo,
  uma lâmina em cada perna.
* Braços: varredura lateral na faixa do tronco; o ombro é onde a área cai de "tronco"
  para "braço". Só a seção do braço é cortada.
"""
from __future__ import annotations

import numpy as np
import trimesh
from scipy.spatial import cKDTree

from ..connectors.shapes import to_manifold
from ..cutting.component_detection import split_components
from .labels import NAME_COLORS, PALETTE, PartLabel, Segmentation
from .slab import GAP, Slab, cut_with_slabs, local_section, section_regions

_X_UP = [[0, 1, 0, 0], [0, 0, 1, 0], [1, 0, 0, 0]]  # (x, y, z) -> (y, z, x)


def _regions(cs):
    out = []
    for r in cs.decompose():
        a = r.area()
        if a > 1e-6:
            out.append((a, r.bounds(), r))
    return out


def _central(regions, cx, cy):
    best, best_d = None, None
    for item in regions:
        a, (x0, y0, x1, y1), _ = item
        inside = x0 <= cx <= x1 and y0 <= cy <= y1
        d = 0.0 if inside else abs(cx - (x0 + x1) / 2) + abs(cy - (y0 + y1) / 2)
        if best is None or d < best_d or (d == best_d and a > best[0]):
            best, best_d = item, d
    return best


def find_base(m, lo, hi):
    H = hi[2] - lo[2]
    zs = np.linspace(lo[2] + 0.004 * H, lo[2] + 0.3 * H, 90)
    areas = np.array([m.slice(float(z)).area() for z in zs])
    a0 = float(np.median(areas[:3]))
    if a0 <= 0:
        return None
    # base é uma placa: uma peça só embaixo. Dois sapatos apoiados no chão não são base.
    big = [r for r in m.slice(float(zs[1])).decompose() if r.area() > 0.05 * a0]
    if len(big) != 1:
        return None
    idx = np.nonzero(areas < 0.5 * a0)[0]
    if len(idx) == 0:
        return None
    i = int(idx[0])
    z_cut = float(zs[i]) + 0.2
    if z_cut - lo[2] > 0.2 * H:
        return None
    above = m.slice(min(z_cut + 0.02 * H, hi[2])).area()
    if a0 < 2.0 * max(above, 1e-9):
        return None
    return z_cut


def find_neck(m, lo, hi, cx, cy, z_min):
    H = hi[2] - lo[2]
    zs = np.linspace(max(lo[2] + 0.30 * H, z_min), lo[2] + 0.95 * H, 150)
    areas, counts, regs_at = [], [], []
    for z in zs:
        regs = _regions(m.slice(float(z)))
        c = _central(regs, cx, cy) if regs else None
        areas.append(c[0] if c else 0.0)
        counts.append(len(regs))
        regs_at.append(c)
    areas = np.array(areas)
    best = None
    for i, z in enumerate(zs):
        a = areas[i]
        if a <= 0:
            continue
        above, below = areas[i:].max(), areas[: i + 1].max()
        # cabeça bem maior que a ligação (Funko: cabeça apoiada nos ombros, quase sem pescoço)
        # aceita um tronco só um pouco mais largo que a ligação
        need_below = 1.25 if above >= 2.5 * a else 1.5
        if above < 1.8 * a or below < need_below * a:
            continue
        if best is None or a < best[0]:
            best = (a, float(z), above)
    return None if best is None else best[1]


def find_crotch(m, lo, hi, cx, z_start, z_top):
    H = hi[2] - lo[2]
    W = hi[0] - lo[0]
    zs = np.linspace(z_start, z_top, 120)
    crotch = None
    started = False
    for z in zs:
        regs = _regions(m.slice(float(z)))
        if not regs:
            continue
        big = max(a for a, _, _ in regs)
        central = [r for r in regs if r[0] > 0.15 * big and abs((r[1][0] + r[1][2]) / 2 - cx) < 0.3 * W]
        if len(central) >= 2:
            crotch, started = float(z), True
        elif started:
            break
        elif z > z_start + 0.1 * H:
            break
    if crotch is None or crotch < z_start + 0.03 * H:
        return None
    return crotch


def find_shoulder(band_main, lo, hi, cx, side):
    rot = band_main.transform(_X_UP)
    x_end = hi[0] if side > 0 else lo[0]
    xs = np.linspace(cx, x_end, 140)[1:-1]
    areas = np.array([rot.slice(float(x)).area() for x in xs])
    present = np.nonzero(areas > 1e-6)[0]
    if len(present) < 8:
        return None
    outer = areas[present[int(len(present) * 0.6):]]
    a_arm = float(np.median(outer))
    if a_arm <= 0 or areas.max() < 2.5 * a_arm:
        return None
    idx = np.nonzero(areas > 2.0 * a_arm)[0]
    if len(idx) == 0:
        return None
    j = int(idx.max())
    while j < len(xs) - 1 and areas[j] > 1.5 * a_arm:
        j += 1
    return float(xs[j])


def _side_comp(tree, comp_of, verts, slab: Slab, sign: int):
    """Qual pedaço fica de cada lado da lâmina."""
    n = slab.normal / np.linalg.norm(slab.normal)
    # um ponto no meio da região cortada, um pouco para dentro do lado pedido
    b = slab.footprint.bounds()
    u = np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2, sign * 1.0, 1.0])
    p = (slab.frame @ u)[:3]
    _, idx = tree.query(p, k=min(1024, len(verts)))
    for i in np.atleast_1d(idx):
        if sign * float((verts[i] - slab.origin) @ n) > GAP / 4:
            return int(comp_of[i])
    return None


def propose(mesh: trimesh.Trimesh) -> Segmentation:
    notes: list[str] = []
    pieces = split_components(mesh)
    body = pieces[0] if len(pieces) > 1 else mesh
    if len(pieces) > 1:
        body = max(pieces, key=lambda p: abs(p.volume))
    m = to_manifold(body)
    if m.status().name != "NoError" or m.is_empty():
        from ..cutting.plane_cut import CutError
        raise CutError("A malha tem buracos ou defeitos e não é um sólido fechado. Use “Corrigir malha” "
                       "(Ctrl+R) e tente de novo.", needs_repair=True)
    lo, hi = np.asarray(body.bounds, float)
    cx, cy = float((lo[0] + hi[0]) / 2), float((lo[1] + hi[1]) / 2)
    H = hi[2] - lo[2]
    slabs: list[Slab] = []  # a/b aqui são NOMES (lado +, lado -)

    z_base = find_base(m, lo, hi)
    if z_base is not None:
        cs, _ = local_section(m, (cx, cy, z_base), (0, 0, 1))
        regs = section_regions(cs)
        if regs:
            fp = regs[0]
            for r in regs[1:]:
                fp = fp + r
            slabs.append(Slab(np.array([cx, cy, z_base]), np.array([0, 0, 1.0]), fp, None, "Base"))
    z_floor = z_base if z_base is not None else lo[2]

    z_neck = find_neck(m, lo, hi, cx, cy, z_floor + 0.2 * H)
    if z_neck is not None:
        cs, _ = local_section(m, (cx, cy, z_neck), (0, 0, 1))
        regs = [(r.area(), r.bounds(), r) for r in section_regions(cs)]
        # no referencial local de uma normal +Z, (u, v) = (y, x)? usa o centro projetado
        frame_c = np.linalg.inv(Slab(np.array([cx, cy, z_neck]), np.array([0, 0, 1.0]), None).frame) \
            @ np.array([cx, cy, z_neck, 1.0])
        c = _central(regs, frame_c[0], frame_c[1])
        if c is not None:
            slabs.append(Slab(np.array([cx, cy, z_neck]), np.array([0, 0, 1.0]), c[2], "Cabeça", None))
    else:
        notes.append("Não encontrei um pescoço claro (a cabeça não é bem mais larga que a ligação). "
                     "Pinte a cabeça com o pincel.")
    z_top = z_neck if z_neck is not None else lo[2] + 0.7 * H

    crotch = find_crotch(m, lo, hi, cx, z_floor + 0.01 * H, z_top)
    if crotch is not None:
        z_leg = crotch - max(1.0, 0.03 * H)
        if z_leg > z_floor + 0.03 * H:
            origin = np.array([cx, cy, z_leg])
            cs, frame = local_section(m, origin, (0, 0, 1))
            regs = sorted(section_regions(cs), key=lambda r: -r.area())
            W = hi[0] - lo[0]
            legs = []
            for r in regs:
                b = r.bounds()
                wc = frame @ np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2, 0, 1.0])
                if abs(wc[0] - cx) < 0.3 * W:
                    legs.append((wc[0], r))
                if len(legs) == 2:
                    break
            if len(legs) == 2:
                for x, r in sorted(legs, key=lambda t: t[0]):
                    name = "Perna direita" if x < cx else "Perna esquerda"
                    slabs.append(Slab(origin, np.array([0, 0, 1.0]), r, None, name))
    if crotch is None or not any(s.b and s.b.startswith("Perna") for s in slabs):
        notes.append("As pernas não aparecem separadas (sentado, vestido ou pernas juntas). Pinte-as se quiser.")

    z_band = crotch if crotch is not None else z_floor + 0.25 * H
    band = m.trim_by_plane((0, 0, 1), float(z_band)).trim_by_plane((0, 0, -1), -float(z_top))
    band_parts = sorted(band.decompose(), key=lambda p: -p.volume()) if not band.is_empty() else []
    if band_parts:
        main = band_parts[0]
        for name, side in (("Braço direito", -1), ("Braço esquerdo", 1)):
            x = find_shoulder(main, lo, hi, cx, side)
            if x is None:
                notes.append(f"{name}: não encontrei um ombro claro (braço colado ao corpo?). Pinte-o se quiser.")
                continue
            origin = np.array([x, cy, (z_band + z_top) / 2])
            normal = np.array([float(side), 0, 0])
            cs_band, _ = local_section(main, origin, normal)
            breg = sorted(section_regions(cs_band), key=lambda r: -r.area())
            if not breg:
                continue
            cs_full, frame = local_section(m, origin, normal)
            full = section_regions(cs_full)
            pick = max(full, key=lambda r: (r ^ breg[0]).area(), default=None)
            if pick is None or (pick ^ breg[0]).area() < 0.5 * breg[0].area():
                continue
            # o plano do ombro não pode atravessar a cabeça nem descer até as pernas/pés: se a
            # seção dele está ligada a isso, aqui não dá para separar só o braço (melhor não
            # propor do que fatiar a cabeça e as pernas em faixas)
            b = pick.bounds()
            corners = np.array([[b[0], b[1], 0, 1], [b[2], b[1], 0, 1], [b[0], b[3], 0, 1], [b[2], b[3], 0, 1]])
            zs_pick = (frame @ corners.T)[2]
            if zs_pick.max() > z_top + 0.03 * H or zs_pick.min() < z_floor + 0.08 * H:
                notes.append(f"{name}: colado à cabeça ou às pernas; não separei automaticamente. "
                             "Pinte-o se quiser.")
                continue
            slabs.append(Slab(origin, normal, pick, name, None))
    else:
        notes.append("Não encontrei o tronco para procurar os braços.")

    # ---- corta com as lâminas e dá nome aos pedaços
    comps = cut_with_slabs(m, slabs)
    verts = np.vstack([c.vertices for c in comps])
    comp_of = np.concatenate([np.full(len(c.vertices), i) for i, c in enumerate(comps)])
    tree = cKDTree(verts)
    names: dict[int, str] = {}
    priority = []
    for s in slabs:
        for name, sign in ((s.a, 1), (s.b, -1)):
            if name:
                priority.append((name, s, sign))
    for name, s, sign in priority:
        ci = _side_comp(tree, comp_of, verts, s, sign)
        if ci is None:
            continue
        if ci in names and names[ci] != name:
            notes.append(f"{name} e {names[ci]} continuam ligados por outro ponto; corrija com o pincel.")
            continue
        names.setdefault(ci, name)
    unnamed = [i for i in range(len(comps)) if i not in names]
    if unnamed:
        body_i = max(unnamed, key=lambda i: abs(comps[i].volume))
        names[body_i] = "Corpo"
        k = 1
        for i in sorted(unnamed, key=lambda i: -abs(comps[i].volume)):
            if i == body_i:
                continue
            if abs(comps[i].volume) < 1e-3 * abs(body.volume):
                names[i] = "Corpo"  # migalha: fica com o corpo
                continue
            names[i] = f"Parte {k}"
            k += 1

    # ---- pintura: cada face do modelo recebe a parte do pedaço mais próximo
    order = ["Cabeça", "Corpo", "Braço direito", "Braço esquerdo", "Perna direita", "Perna esquerda", "Base"]
    used = sorted(set(names.values()), key=lambda n: (order.index(n) if n in order else 99, n))
    parts = []
    for n in used:
        parts.append(PartLabel(n, NAME_COLORS.get(n, PALETTE[(len(parts) + 6) % len(PALETTE)])))
    index = {p.name: i for i, p in enumerate(parts)}
    comp_label = np.array([index[names[i]] for i in range(len(comps))])
    labels = np.zeros(len(mesh.faces), dtype=np.int32)
    centers = mesh.triangles_center
    if len(pieces) > 1:
        # acessórios soltos: cada um vira uma parte; migalhas soltas (sujeira de IA) ficam com
        # a parte mais próxima em vez de virar centenas de "acessórios"
        from ..core.mesh_validation import component_labels, fragment_mask
        cl = component_labels(mesh)
        sizes = np.bincount(cl)
        big = int(sizes.argmax())
        crumbs = fragment_mask(mesh, cl)
        attach = (cl == big) | crumbs[cl]
        _, idx = tree.query(centers[attach], workers=-1)
        labels[attach] = comp_label[comp_of[idx]]
        acc_ids = [k for k in range(len(sizes)) if k != big and not crumbs[k]]
        acc_label = np.full(len(sizes), -1, dtype=np.int64)
        for j, k in enumerate(sorted(acc_ids, key=lambda k: -sizes[k])):
            parts.append(PartLabel(f"Acessório {j + 1}", PALETTE[(len(parts) + 3) % len(PALETTE)]))
            acc_label[k] = len(parts) - 1
        own = acc_label[cl] >= 0
        labels[own] = acc_label[cl][own]
    else:
        _, idx = tree.query(centers, workers=-1)
        labels[:] = comp_label[comp_of[idx]]
    hints = []
    for s in slabs:
        a = index.get(s.a) if s.a else None
        b = index.get(s.b) if s.b else None
        if a is None:
            ci = _side_comp(tree, comp_of, verts, s, 1)
            a = comp_label[ci] if ci is not None else None
        if b is None:
            ci = _side_comp(tree, comp_of, verts, s, -1)
            b = comp_label[ci] if ci is not None else None
        if a is not None and b is not None and a != b:
            hints.append(Slab(s.origin, s.normal, s.footprint, int(a), int(b)))
    return Segmentation(labels, parts, hints, notes)
