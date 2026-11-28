"""FASES 3 e 4: gerar a geometria dos encaixes e validar o resultado.

Encaixes são "modificadores" não destrutivos: cada peça guarda a malha base
(sem encaixes) e a malha final é sempre reconstruída como

    base  ∪ pinos de todas as juntas em que ela leva pino
          − cavidades/bolsões de todas as juntas em que ela leva cavidade

Assim dá para trocar o tipo de encaixe, mover ou remover, sem refazer o corte.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import manifold3d as mf
import numpy as np
import trimesh

from .shapes import (
    JointConfig, apply, cavity_solid, footprint_section, frame_matrix, magnet_pockets, pin_solid,
    to_manifold, to_trimesh,
)

MIRROR_Z = np.diag([1.0, 1.0, -1.0, 1.0])


@dataclass
class Check:
    label: str
    ok: bool
    detail: str = ""


@dataclass
class JointBuild:
    joint_id: str
    meshes: dict  # part_id -> trimesh (com TODOS os encaixes da peça)
    checks: list[Check] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return all(c.ok for c in self.checks)


def joint_axis(joint: dict, cfg: JointConfig) -> np.ndarray:
    """Direção de montagem: da peça com pino para a peça com cavidade."""
    n = np.asarray(joint["plano"]["normal"], float)
    n = n / np.linalg.norm(n)
    return n if cfg.pin_on == "b" else -n


def _local_to_world(joint: dict, cfg: JointConfig) -> np.ndarray:
    frame = frame_matrix(joint["plano"]["origem"], joint["plano"]["normal"])
    return frame @ MIRROR_Z if cfg.pin_on == "a" else frame


def joint_solids(joint: dict, cfg: JointConfig, grow: float = 0.0, grow_pin: float | None = None):
    """Sólidos no mundo: {'pin_part': id, 'cav_part': id, 'add': [...], 'sub_pin': [...], 'sub_cav': [...]}.

    ``grow`` engorda cavidades/bolsões (usado para checar a parede mínima)."""
    m = _local_to_world(joint, cfg)
    pin_part = joint["b"] if cfg.pin_on == "b" else joint["a"]
    cav_part = joint["a"] if cfg.pin_on == "b" else joint["b"]
    add, sub_pin, sub_cav = [], [], []
    for c in cfg.connectors:
        if c.kind == "ima":
            below, above = magnet_pockets(c, cfg.clearance + grow, cfg.depth_clearance + grow)
            sub_pin.append(apply(below, m))
            sub_cav.append(apply(above, m))
        else:
            if grow_pin is not None:
                add.append(apply(pin_solid(c, extra=grow_pin, chamfer=False), m))
            else:
                add.append(apply(pin_solid(c), m))
            sub_cav.append(apply(cavity_solid(c, cfg.clearance + grow, cfg.depth_clearance + grow), m))
    return {"pin_part": pin_part, "cav_part": cav_part, "add": add, "sub_pin": sub_pin, "sub_cav": sub_cav}


def _ops_for(part_id: str, joints, override=None):
    adds, subs = [], []
    for j in joints:
        cfg_d = override[1] if override and j["id"] == override[0] else j.get("encaixe")
        if not cfg_d:
            continue
        cfg = cfg_d if isinstance(cfg_d, JointConfig) else JointConfig.from_dict(cfg_d)
        if not cfg.connectors:
            continue
        s = joint_solids(j, cfg)
        if s["pin_part"] == part_id:
            adds += s["add"]
            subs += s["sub_pin"]
        if s["cav_part"] == part_id:
            subs += s["sub_cav"]
    return adds, subs


def rebuild_manifold(base: trimesh.Trimesh, part_id: str, joints, override=None) -> mf.Manifold:
    m = to_manifold(base)
    adds, subs = _ops_for(part_id, joints, override)
    for a in adds:
        m = m + a
    for s in subs:
        m = m - s
    return m


def _vol(m: mf.Manifold) -> float:
    return float(m.volume())


def _tol(*vols) -> float:
    return 1e-3 + 1e-6 * max(vols + (1.0,))


def build_joint(parts: dict, joints: list[dict], joint: dict, cfg: JointConfig) -> JointBuild:
    """``parts``: part_id -> (base_mesh). Retorna malhas novas das duas peças + verificações."""
    a_id, b_id = joint["a"], joint["b"]
    others = [j for j in joints if j["id"] != joint["id"]]
    before = {pid: rebuild_manifold(parts[pid], pid, others) for pid in (a_id, b_id)}
    after = {pid: rebuild_manifold(parts[pid], pid, joints, (joint["id"], cfg)) for pid in (a_id, b_id)}
    s = joint_solids(joint, cfg)
    pin_id, cav_id = s["pin_part"], s["cav_part"]
    pin_b, pin_n = before[pin_id], after[pin_id]
    cav_b, cav_n = before[cav_id], after[cav_id]
    checks: list[Check] = []
    pins = [c for c in cfg.connectors if c.kind != "ima"]
    mags = [c for c in cfg.connectors if c.kind == "ima"]

    if pins:
        expected = sum(_vol(p - pin_b) for p in s["add"])
        gained = _vol(pin_n) - _vol(pin_b)
        ok = expected > 0 and abs(gained - expected) <= 0.02 * expected + _tol(expected)
        checks.append(Check("O pino pertence à peça certa", ok,
                            f"+{gained:.1f} mm³ de pino incorporados à peça"))
    if mags:
        removed = _vol(pin_b) - _vol(pin_n)
        checks.append(Check("Bolsões dos ímãs abertos nas duas peças", removed > 0,
                            f"{removed:.1f} mm³ removidos da peça com pino"))
    expected_cav = sum(_vol(c ^ cav_b) for c in s["sub_cav"])
    removed_cav = _vol(cav_b) - _vol(cav_n)
    ok = expected_cav > 0 and abs(removed_cav - expected_cav) <= 0.02 * expected_cav + _tol(expected_cav)
    checks.append(Check("A cavidade foi subtraída da outra peça", ok,
                        f"{removed_cav:.1f} mm³ removidos"))

    inter = _vol(pin_n ^ cav_n)
    checks.append(Check("Sem interferência entre as peças", inter <= _tol(_vol(pin_n)),
                        f"volume sobreposto: {inter:.4f} mm³"))

    if pins:
        tight = joint_solids(joint, cfg, grow_pin=max(cfg.clearance * 0.8, 0.0))
        clash = sum(_vol(p ^ cav_n) for p in tight["add"])
        loose = joint_solids(joint, cfg, grow_pin=cfg.clearance + 0.05)
        touch = sum(_vol(p ^ cav_n) for p in loose["add"])
        ok = clash <= _tol(clash) and (touch > 0 or cfg.clearance <= 0)
        checks.append(Check("A folga corresponde à configuração", ok,
                            f"{cfg.clearance:.2f} mm por lado e {cfg.depth_clearance:.2f} mm no fundo"))

    wall = max(cfg.min_wall - 0.05, 0.0)
    grown = joint_solids(joint, cfg, grow=wall)
    axis = joint_axis(joint, cfg)
    origin = np.asarray(joint["plano"]["origem"], float)
    off = float(np.dot(axis, origin)) + 0.05

    def outside(g, piece, direction, offset):
        return _vol((g - parts_manifold(piece)).trim_by_plane(tuple(direction), offset))

    out_cav = sum(outside(g, parts[cav_id], axis, off) for g in grown["sub_cav"])
    out_pin = sum(outside(g, parts[pin_id], -axis, -off + 0.1) for g in grown["sub_pin"])
    ok = out_cav <= _tol(out_cav) and out_pin <= _tol(out_pin)
    checks.append(Check("Não atravessa a superfície externa e a parede restante é adequada", ok,
                        f"parede mínima de {cfg.min_wall:.1f} mm em volta da cavidade"))

    fps = [footprint_section(c, cfg.clearance) for c in cfg.connectors]
    overlap = 0.0
    for i in range(len(fps)):
        for j in range(i + 1, len(fps)):
            overlap += float((fps[i] ^ fps[j]).area())
    checks.append(Check("Encaixes não colidem entre si", overlap <= 1e-6,
                        f"{len(cfg.connectors)} encaixe(s)"))

    hmax = max([c.height for c in cfg.connectors] + [1.0])
    collide = 0.0
    for t in (0.25, 0.5, 1.0, 1.2):
        moved = pin_n.translate(tuple(-axis * t * hmax))
        collide += _vol(moved ^ cav_n)
    checks.append(Check("As peças podem ser montadas na direção prevista", collide <= _tol(collide),
                        "simulação de aproximação ao longo do eixo do encaixe"))

    meshes = {pid: to_trimesh(after[pid]) for pid in (a_id, b_id)}
    closed = all(m.is_watertight and m.is_winding_consistent for m in meshes.values())
    checks.append(Check("Peças continuam fechadas", closed, "prontas para o fatiador"))
    return JointBuild(joint["id"], meshes, checks)


_manifold_cache: dict[int, tuple[trimesh.Trimesh, mf.Manifold]] = {}


def parts_manifold(mesh: trimesh.Trimesh) -> mf.Manifold:
    # a malha fica guardada junto: id() só é único enquanto o objeto existe
    hit = _manifold_cache.get(id(mesh))
    if hit is not None and hit[0] is mesh:
        return hit[1]
    if len(_manifold_cache) > 32:
        _manifold_cache.clear()
    m = to_manifold(mesh)
    _manifold_cache[id(mesh)] = (mesh, m)
    return m


def clear_cache() -> None:
    _manifold_cache.clear()


def preview_meshes(joint: dict, cfg: JointConfig) -> tuple[list[trimesh.Trimesh], list[trimesh.Trimesh]]:
    """(pinos, cavidades) como malhas para desenhar a prévia, sem booleanas."""
    s = joint_solids(joint, cfg)
    pins = [to_trimesh(p) for p in s["add"]]
    cavs = [to_trimesh(c) for c in s["sub_cav"] + s["sub_pin"]]
    return pins, cavs
