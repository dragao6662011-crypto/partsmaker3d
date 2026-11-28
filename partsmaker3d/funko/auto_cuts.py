"""Modo Funko: sugestão automática dos cortes (cabeça, braços, pernas, acessórios).

Tudo é feito por regras geométricas simples sobre fatias da malha, e cada
sugestão é só um ponto de partida que o usuário ajusta, liga/desliga e aprova.
Nada assume que todo personagem tenha a mesma estrutura: se uma região não é
encontrada com clareza, ela simplesmente não é sugerida e o motivo é explicado.

Convenções: Z para cima; o personagem olha para -Y (vista frontal). "Direito" e
"esquerdo" são do ponto de vista do personagem (o braço direito fica em -X).

* Cabeça: a fatia horizontal da região central com menor área entre a cabeça e o
  tronco (o pescoço). Precisa ser bem mais fina que o que está acima e abaixo.
* Pernas: a altura em que a fatia deixa de ter duas regiões centrais separadas
  (a virilha); o corte fica um pouco abaixo, pegando as duas pernas.
* Braços: varredura lateral (fatias em X) na faixa do tronco; o ombro é onde a área
  cai de "tronco" para "braço". O plano não pode atravessar as pernas.
* Acessórios: partes que não estão ligadas ao corpo viram peças separadas.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import manifold3d as mf
import numpy as np
import trimesh

from ..cutting.component_detection import split_components
from ..cutting.plane_cut import CutError, CutPlane, PlaneControls, cut_mesh, plane_from_controls

KEYS = ("acessorios", "cabeca", "braco_dir", "braco_esq", "pernas")
LABELS = {
    "acessorios": "Separar acessórios",
    "cabeca": "Cabeça (pescoço)",
    "braco_dir": "Braço direito (ombro)",
    "braco_esq": "Braço esquerdo (ombro)",
    "pernas": "Pernas (quadril)",
}
COLORS = {
    "acessorios": (0.75, 0.75, 0.75),
    "cabeca": (1.0, 0.62, 0.25),
    "braco_dir": (0.35, 0.8, 0.45),
    "braco_esq": (0.25, 0.75, 0.9),
    "pernas": (0.85, 0.45, 0.9),
}


@dataclass
class FunkoCut:
    key: str
    controls: PlaneControls | None  # None para "acessórios" (não é um plano)
    reason: str
    enabled: bool = True
    count: int = 0  # acessórios: quantas peças soltas

    @property
    def label(self) -> str:
        return LABELS[self.key]

    def plane(self, bounds) -> CutPlane | None:
        return None if self.controls is None else plane_from_controls(bounds, self.controls)


@dataclass
class FunkoPlan:
    cuts: list[FunkoCut]
    notes: list[str] = field(default_factory=list)

    def get(self, key):
        return next((c for c in self.cuts if c.key == key), None)


# ----------------------------------------------------------------- fatias
def _manifold(mesh: trimesh.Trimesh) -> mf.Manifold:
    return mf.Manifold(mf.Mesh64(vert_properties=np.array(mesh.vertices, dtype=np.float64, order="C", copy=True),
                                 tri_verts=np.array(mesh.faces, dtype=np.uint64, order="C", copy=True)))


def _regions(cs: mf.CrossSection):
    """[(área, (x0, y0, x1, y1))] das regiões de uma fatia."""
    out = []
    for r in cs.decompose():
        a = r.area()
        if a > 1e-6:
            out.append((a, r.bounds()))
    return out


# eixo X vira "altura": (x, y, z) -> (y, z, x)
_X_UP = [[0, 1, 0, 0], [0, 0, 1, 0], [1, 0, 0, 0]]


def _central(regions, cx, cy):
    """Região que contém (ou está mais perto de) o centro."""
    best, best_d = None, None
    for a, (x0, y0, x1, y1) in regions:
        inside = x0 <= cx <= x1 and y0 <= cy <= y1
        d = 0.0 if inside else min(abs(cx - (x0 + x1) / 2), 1e9)
        if best is None or d < best_d or (d == best_d and a > best[0]):
            best, best_d = (a, (x0, y0, x1, y1)), d
    return best


# --------------------------------------------------------------- análise
def _find_neck(m, lo, hi, cx, cy):
    H = hi[2] - lo[2]
    zs = np.linspace(lo[2] + 0.30 * H, lo[2] + 0.95 * H, 140)
    areas, counts = [], []
    for z in zs:
        regs = _regions(m.slice(float(z)))
        c = _central(regs, cx, cy) if regs else None
        areas.append(c[0] if c else 0.0)
        counts.append(len(regs))
    areas = np.array(areas)
    best = None
    for i, z in enumerate(zs):
        a = areas[i]
        if a <= 0:
            continue
        above, below = areas[i:].max(), areas[: i + 1].max()
        if above < 1.8 * a or below < 1.5 * a:
            continue
        score = a * (1.0 if counts[i] == 1 else 1.3)  # prefere fatia sem braços passando
        if best is None or score < best[0]:
            best = (score, float(z), a, above)
    if best is None:
        return None
    return best[1], best[2], best[3]


def _find_crotch(m, lo, hi, cx, cy, z_top):
    H = hi[2] - lo[2]
    W = hi[0] - lo[0]
    zs = np.linspace(lo[2] + 0.03 * H, z_top, 120)
    crotch = None
    for z in zs:
        regs = _regions(m.slice(float(z)))
        if not regs:
            break
        big = max(a for a, _ in regs)
        central = [r for r in regs if r[0] > 0.15 * big and abs((r[1][0] + r[1][2]) / 2 - cx) < 0.3 * W]
        if len(central) >= 2:
            crotch = float(z)
        else:
            break
    if crotch is None or crotch < lo[2] + 0.08 * H:
        return None
    return crotch


def _find_shoulder(m, lo, hi, cx, z_lo, z_hi, side):
    """Posição X do corte do braço (side=+1 lado +X, -1 lado -X)."""
    band = m.trim_by_plane((0, 0, 1), float(z_lo)).trim_by_plane((0, 0, -1), -float(z_hi))
    if band.is_empty():
        return None
    rot = band.transform(_X_UP)
    x_end = hi[0] if side > 0 else lo[0]
    xs = np.linspace(cx, x_end, 120)[1:-1]
    areas = np.array([rot.slice(float(x)).area() for x in xs])
    present = np.nonzero(areas > 1e-6)[0]
    if len(present) < 8:
        return None
    outer = areas[present[int(len(present) * 0.6):]]
    a_arm = float(np.median(outer))
    if a_arm <= 0 or areas.max() < 2.5 * a_arm:
        return None  # sem diferença clara entre tronco e braço
    idx = np.nonzero(areas > 2.0 * a_arm)[0]
    if len(idx) == 0:
        return None
    j = int(idx.max())  # último ponto ainda "tronco" indo para fora
    while j < len(xs) - 1 and areas[j] > 1.5 * a_arm:
        j += 1
    return float(xs[j])


def suggest_funko_cuts(mesh: trimesh.Trimesh) -> FunkoPlan:
    notes: list[str] = []
    cuts: list[FunkoCut] = []
    pieces = split_components(mesh)
    body = max(pieces, key=lambda p: abs(p.volume)) if len(pieces) > 1 else mesh
    if len(pieces) > 1:
        cuts.append(FunkoCut("acessorios", None,
                             f"O modelo tem {len(pieces) - 1} parte(s) solta(s) do corpo (acessórios, base…). "
                             "Cada uma vira uma peça.", count=len(pieces) - 1))
    m = _manifold(body)
    lo, hi = np.asarray(body.bounds, float)
    center = (lo + hi) / 2
    cx, cy = float(center[0]), float(center[1])
    H = hi[2] - lo[2]

    neck = _find_neck(m, lo, hi, cx, cy)
    if neck:
        z, a, above = neck
        cuts.append(FunkoCut("cabeca", PlaneControls("z", z),
                             f"Parte mais fina entre a cabeça e o corpo ({a:.0f} mm² contra {above:.0f} mm² da cabeça)."))
        z_top = z
    else:
        notes.append("Não encontrei um pescoço claro (a cabeça não é bem mais larga que a ligação). "
                     "Use o Corte por plano para separar a cabeça manualmente.")
        z_top = lo[2] + 0.7 * H

    crotch = _find_crotch(m, lo, hi, cx, cy, z_top)
    if crotch is not None:
        z_leg = max(lo[2] + 0.06 * H, crotch - max(1.0, 0.03 * H))
        legs = FunkoCut("pernas", PlaneControls("z", float(z_leg)),
                        "Logo abaixo de onde as pernas se separam: as duas pernas saem como peças separadas.")
    else:
        legs = None
        notes.append("As pernas não aparecem separadas (personagem sentado, de vestido ou com base). "
                     "Pernas não serão cortadas automaticamente.")

    z_lo = crotch if crotch is not None else lo[2] + 0.25 * H
    for key, side in (("braco_dir", -1), ("braco_esq", 1)):
        x = _find_shoulder(m, lo, hi, cx, z_lo, z_top, side)
        if x is None:
            notes.append(f"{LABELS[key].split(' (')[0]}: não encontrei um ombro claro (braço colado ao corpo?). "
                         "Ajuste manualmente se quiser separar.")
            continue
        # o plano não pode atravessar as pernas nem a parte de baixo do corpo
        piece = body.vertices[(body.vertices[:, 0] - x) * side > 0]
        if len(piece) and piece[:, 2].min() < (lo[2] + 0.08 * H):
            notes.append(f"{LABELS[key].split(' (')[0]}: o corte do ombro pegaria as pernas ou a base; "
                         "não foi sugerido.")
            continue
        cuts.append(FunkoCut(key, PlaneControls("x", x, flipped=side < 0),
                             "Onde o tronco termina e o braço começa."))
    if legs is not None:
        cuts.append(legs)
    order = {k: i for i, k in enumerate(KEYS)}
    cuts.sort(key=lambda c: order[c.key])
    return FunkoPlan(cuts, notes)


# --------------------------------------------------------------- execução
@dataclass
class FunkoResult:
    pieces: list[tuple[str, trimesh.Trimesh]]
    joints: list[tuple[str, str, CutPlane]]  # (nome peça a [lado +], nome peça b, plano)
    notes: list[str]
    done: list[str]


def _split_named(mesh, base_name, names_by_x=None):
    """Separa em componentes; os dois maiores recebem nomes por posição em X."""
    comps = sorted(split_components(mesh), key=lambda p: -abs(p.volume))
    if len(comps) <= 1:
        return [(base_name, mesh)]
    out = []
    if names_by_x and len(comps) >= 2:
        main = sorted(comps[:2], key=lambda p: p.bounds.mean(axis=0)[0])
        out += [(names_by_x[0], main[0]), (names_by_x[1], main[1])]
        rest = comps[2:]
    else:
        out.append((base_name, comps[0]))
        rest = comps[1:]
    out += [(f"{base_name} - pedaço {i + 1}", c) for i, c in enumerate(rest)]
    return out


def execute_funko(mesh: trimesh.Trimesh, plan: FunkoPlan) -> FunkoResult:
    """Executa os cortes aprovados, em ordem (pesado: rodar em segundo plano)."""
    notes, done = [], []
    joints: list[tuple[str, str, CutPlane]] = []
    pieces: dict[str, trimesh.Trimesh] = {}
    body = mesh
    bounds = np.asarray(mesh.bounds, float)
    acc = plan.get("acessorios")
    if acc and acc.enabled:
        comps = sorted(split_components(mesh), key=lambda p: -abs(p.volume))
        body = comps[0]
        for i, c in enumerate(comps[1:]):
            pieces[f"Acessório {i + 1}"] = c
        done.append(acc.label)
    pieces["Corpo"] = body

    for key in ("cabeca", "braco_dir", "braco_esq", "pernas"):
        cut = plan.get(key)
        if cut is None or not cut.enabled:
            continue
        plane = cut.plane(bounds)
        target = pieces["Corpo"]
        try:
            res = cut_mesh(target, plane)
        except CutError as exc:
            notes.append(f"{cut.label}: {exc}")
            continue
        if not res.valid:
            failed = "; ".join(c.label for c in res.checks if not c.ok)
            notes.append(f"{cut.label}: corte não aprovado na verificação ({failed}); pulado.")
            continue
        if key == "cabeca":
            pieces["Corpo"] = res.negative
            for name, part in _split_named(res.positive, "Cabeça"):
                pieces[name] = part
                joints.append((name, "Corpo", plane))
        elif key in ("braco_dir", "braco_esq"):
            name = "Braço direito" if key == "braco_dir" else "Braço esquerdo"
            pieces["Corpo"] = res.negative
            for n, part in _split_named(res.positive, name):
                pieces[n] = part
                joints.append((n, "Corpo", plane))
        else:  # pernas: lado de baixo
            pieces["Corpo"] = res.positive
            for n, part in _split_named(res.negative, "Pernas", ("Perna direita", "Perna esquerda")):
                pieces[n] = part
                joints.append(("Corpo", n, plane))
        done.append(cut.label)
    order = ["Cabeça", "Corpo", "Braço direito", "Braço esquerdo", "Perna direita", "Perna esquerda"]
    names = sorted(pieces, key=lambda n: (order.index(n) if n in order else len(order), n))
    return FunkoResult([(n, pieces[n]) for n in names], joints, notes, done)
