"""Operações do documento, independentes da interface.

Cada operação cria malhas novas, monta o novo ``DocState`` e o registra no
histórico com ``Document.apply``. A interface só chama estas funções, o que
permite testá-las sem abrir janelas.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np

from ..core import transform as tf
from ..core.mesh_import import ImportResult
from ..core.mesh_repair import RepairOptions, RepairResult, repair_mesh
from ..core.part import Part, new_id, palette_color
from ..core.units import Unit
from ..cutting.component_detection import split_components
from .document import Document


@dataclass
class ImportOptions:
    file_unit: Unit = Unit.MM
    target_height_mm: float | None = None  # escala uniforme opcional
    y_up_to_z_up: bool = False
    repair: bool = True
    repair_options: RepairOptions = field(default_factory=RepairOptions)


@dataclass
class ImportOutcome:
    parts: list[Part]
    repairs: list[RepairResult]
    scale_factor: float


def prepare_import(result: ImportResult, options: ImportOptions, color_offset: int = 0,
                   reports=None) -> ImportOutcome:
    """Executa o pipeline de importação sobre cópias (pesado: rodar em segundo plano)."""
    meshes = [(m.name, m.mesh) for m in result.meshes]
    colors = [m.colors for m in result.meshes]
    factor = options.file_unit.to_mm
    if options.y_up_to_z_up:
        meshes = [(n, tf.rotated(m, tf.Y_UP_TO_Z_UP)) for n, m in meshes]
        colors = [c and c.transformed(tf.Y_UP_TO_Z_UP) for c in colors]
    if options.target_height_mm:
        lo = np.min([m.bounds[0] for _, m in meshes], axis=0)
        hi = np.max([m.bounds[1] for _, m in meshes], axis=0)
        height_file = float(hi[2] - lo[2])
        factor = tf.height_factor(height_file, options.target_height_mm)
    if factor != 1.0:
        meshes = [(n, tf.scaled(m, factor)) for n, m in meshes]
        colors = [c and c.transformed(_scale_matrix(factor)) for c in colors]

    repairs: list[RepairResult] = []
    parts = []
    for i, (name, mesh) in enumerate(meshes):
        if options.repair:
            # o relatório da leitura vale se a malha não foi girada nem escalada
            before = reports[i] if reports is not None and mesh is result.meshes[i].mesh else None
            rr = repair_mesh(mesh, options.repair_options, name, before)
            repairs.append(rr)
            mesh = rr.mesh
        parts.append(Part(name=name, mesh=mesh, color=palette_color(color_offset + i), source="importação",
                          colors=colors[i]))
    return ImportOutcome(parts=parts, repairs=repairs, scale_factor=factor)


def apply_import(doc: Document, result: ImportResult, options: ImportOptions, outcome: ImportOutcome) -> None:
    first = not doc.parts and doc.original.filename is None
    if first:
        doc.original.path = result.path
        doc.original.filename = os.path.basename(result.path)
        doc.original.format = result.format
        doc.original.data = result.raw_bytes
        doc.original.file_unit = options.file_unit
        doc.original_parts = tuple(
            Part(name=m.name, mesh=m.mesh, source="original", colors=m.colors) for m in result.meshes
        )
        doc.name = os.path.splitext(doc.original.filename)[0]
    fixed = sum(1 for r in outcome.repairs if r.changed)
    doc.apply(
        f"Importar {os.path.basename(result.path)}",
        doc.state.with_parts(list(doc.parts) + outcome.parts),
        {
            "arquivo": result.path,
            "formato": result.format,
            "unidade_arquivo": options.file_unit.value,
            "fator_escala": outcome.scale_factor,
            "y_para_z": options.y_up_to_z_up,
            "reparo": options.repair,
            "pecas_corrigidas": fixed,
            "acoes_reparo": [a for r in outcome.repairs for a in r.actions],
        },
    )


def compute_repairs(parts, options: RepairOptions | None = None) -> list[RepairResult]:
    return [repair_mesh(p.mesh, options, p.name) for p in parts]


def apply_repairs(doc: Document, parts, repairs: list[RepairResult]) -> int:
    changed = {p.id: r for p, r in zip(parts, repairs) if r.changed}
    if not changed:
        return 0
    state = doc.state.with_joints(_drop_joints(doc.state, changed))
    for pid, rr in changed.items():
        state = state.replace_part(pid, state.part(pid).with_(mesh=rr.mesh, base_mesh=None, fit_source=None))
    doc.apply(
        "Corrigir malha" if len(changed) == 1 else f"Corrigir {len(changed)} malhas",
        state,
        {"pecas": [state.part(pid).name for pid in changed],
         "acoes": [a for r in changed.values() for a in r.actions]},
    )
    return len(changed)


def split_part_components(doc: Document, part_id: str) -> int:
    part = doc.state.part(part_id)
    if part is None:
        return 0
    pieces = split_components(part.mesh)
    if len(pieces) <= 1:
        return 1
    new_parts = []
    for i, mesh in enumerate(pieces):
        new_parts.append(Part(
            name=f"{part.name} - Componente {i + 1}", mesh=mesh,
            color=part.color if i == 0 else palette_color(len(doc.parts) + i),
            source="componente desconectado", colors=part.colors,
        ))
    parts = []
    for p in doc.parts:
        parts.extend(new_parts if p.id == part_id else [p])
    doc.apply(f"Separar componentes de {part.name}", doc.state.with_parts(parts),
              {"peca": part.name, "componentes": len(pieces)})
    return len(pieces)


def _drop_joints(state, part_ids) -> tuple:
    """Remove juntas que envolvem as peças e "congela" os encaixes já aplicados nelas."""
    ids = set(part_ids)
    joints = [j for j in state.joints if j["a"] not in ids and j["b"] not in ids]
    return joints


def _transform_parts(doc: Document, part_ids, label: str, matrix, details=None, rigid: bool = True) -> None:
    """Aplica uma transformação afim às peças. Encaixes acompanham transformações
    rígidas (girar/mover) quando as duas peças da junta são transformadas juntas;
    nos outros casos os encaixes ficam incorporados à malha (não editáveis)."""
    ids = set(part_ids)
    m = np.asarray(matrix, float)
    keep_joints, baked = [], set()
    for j in doc.state.joints:
        inside = (j["a"] in ids) + (j["b"] in ids)
        if inside == 0:
            keep_joints.append(j)
        elif inside == 2 and rigid:
            o = m @ np.append(np.asarray(j["plano"]["origem"], float), 1.0)
            n = m[:3, :3] @ np.asarray(j["plano"]["normal"], float)
            n = n / np.linalg.norm(n)
            keep_joints.append({**j, "plano": {"origem": [float(x) for x in o[:3]],
                                               "normal": [float(x) for x in n]}})
        else:
            baked.update((j["a"], j["b"]))
    parts = []
    for p in doc.parts:
        if p.id in ids:
            base = None if (p.base_mesh is None or p.id in baked or not rigid) else tf.rotated(p.base_mesh, m)
            fit_src = None if p.fit_source is None else tf.rotated(p.fit_source, m)
            p = p.with_(mesh=tf.rotated(p.mesh, m), base_mesh=base, params=_moved_params(p.params, m),
                        fit_source=fit_src, colors=p.colors and p.colors.transformed(m))
        elif p.id in baked:
            p = p.with_(base_mesh=None)
        parts.append(p)
    doc.apply(label, doc.state.with_parts(parts).with_joints(keep_joints), details)


def _moved_params(params, m: np.ndarray):
    """Base/totem continua editável se só foi movida; girada ou escalada vira malha comum."""
    if not params or params.get("tipo") != "base":
        return params
    if not np.allclose(m[:3, :3], np.eye(3), atol=1e-9):
        return None
    spec = dict(params["spec"])
    spec["center"] = [float(c + d) for c, d in zip(spec.get("center", (0, 0, 0)), m[:3, 3])]
    return {**params, "spec": spec}


def _scale_matrix(factor: float, about=None) -> np.ndarray:
    m = np.eye(4) * factor
    m[3, 3] = 1.0
    if about is not None:
        about = np.asarray(about, float)
        m[:3, 3] = about - about * factor
    return m


def scale_uniform(doc: Document, part_ids, factor: float, about=None) -> None:
    if not np.isfinite(factor) or factor <= 0:
        raise ValueError("O fator de escala precisa ser positivo.")
    _transform_parts(doc, part_ids, f"Escala uniforme ×{factor:.4g}", _scale_matrix(factor, about),
                     {"fator": factor}, rigid=False)


def scale_to_height(doc: Document, part_ids, target_height_mm: float) -> float:
    ids = set(part_ids)
    sel = [p for p in doc.parts if p.id in ids]
    lo = np.min([p.bounds[0] for p in sel], axis=0)
    hi = np.max([p.bounds[1] for p in sel], axis=0)
    factor = tf.height_factor(float(hi[2] - lo[2]), target_height_mm)
    _transform_parts(doc, ids, f"Definir altura {target_height_mm:g} mm", _scale_matrix(factor, lo),
                     {"altura_mm": target_height_mm, "fator": factor}, rigid=False)
    return factor


def rotate(doc: Document, part_ids, axis: str, degrees: float) -> None:
    ids = set(part_ids)
    sel = [p for p in doc.parts if p.id in ids]
    lo = np.min([p.bounds[0] for p in sel], axis=0)
    hi = np.max([p.bounds[1] for p in sel], axis=0)
    center = (lo + hi) / 2
    t1 = np.eye(4); t1[:3, 3] = -center
    t2 = np.eye(4); t2[:3, 3] = center
    m = t2 @ tf.rotation_about_axis(axis, degrees) @ t1
    _transform_parts(doc, ids, f"Girar {degrees:g}° em {axis.upper()}", m, {"eixo": axis, "graus": degrees})


def place_on_floor(doc: Document) -> None:
    bounds = doc.state.bounds()
    if bounds is None:
        return
    _transform_parts(doc, [p.id for p in doc.parts], "Apoiar na mesa", tf.drop_to_floor_matrix(bounds))


def rename_part(doc: Document, part_id: str, name: str) -> None:
    part = doc.state.part(part_id)
    name = name.strip()
    if part is None or not name or name == part.name:
        return
    doc.apply(f"Renomear para {name}", doc.state.replace_part(part_id, part.with_(name=name)),
              {"de": part.name, "para": name})


def set_visible(doc: Document, part_id: str, visible: bool) -> None:
    """Visibilidade não entra no histórico (é só visualização)."""
    part = doc.state.part(part_id)
    if part is None or part.visible == visible:
        return
    # altera o estado atual sem criar entrada de histórico
    doc.history._entries[doc.history._index] = doc.history._entries[doc.history._index].__class__(
        doc.history._entries[doc.history._index].label,
        doc.state.replace_part(part_id, part.with_(visible=visible)),
        doc.history._entries[doc.history._index].timestamp,
    )
    doc.dirty = True


def set_color(doc: Document, part_id: str, color) -> None:
    part = doc.state.part(part_id)
    if part is None:
        return
    doc.apply(f"Cor de {part.name}", doc.state.replace_part(part_id, part.with_(color=tuple(color))))


def delete_parts(doc: Document, part_ids) -> None:
    ids = set(part_ids)
    names = [p.name for p in doc.parts if p.id in ids]
    if not names:
        return
    doc.apply("Excluir " + (names[0] if len(names) == 1 else f"{len(names)} peças"),
              doc.state.with_parts(p for p in doc.parts if p.id not in ids)
              .with_joints(_drop_joints(doc.state, ids)), {"pecas": names})


def restore_original(doc: Document) -> None:
    """Volta às malhas exatamente como foram lidas do arquivo (desfazível)."""
    if not doc.original_parts:
        return
    factor = doc.original.file_unit.to_mm
    parts = [Part(name=p.name, mesh=tf.scaled(p.mesh, factor) if factor != 1 else p.mesh,
                  color=palette_color(i), source="original",
                  colors=p.colors and (p.colors.transformed(_scale_matrix(factor)) if factor != 1 else p.colors))
             for i, p in enumerate(doc.original_parts)]
    doc.apply("Restaurar original", doc.state.with_parts(parts))


# ------------------------------------------------------------------ cortes
def compute_cut(part: Part, plane):
    """Calcula o corte (pesado: rodar em segundo plano). Lança CutError."""
    from ..cutting.plane_cut import cut_mesh

    return cut_mesh(part.mesh, plane)


def apply_cut(doc: Document, part_id: str, result) -> tuple[str, str]:
    """Substitui a peça pelas duas metades, na mesma posição da lista. Retorna os ids."""
    from ..cutting.plane_cut import side_names

    part = doc.state.part(part_id)
    if part is None:
        raise ValueError("Peça não encontrada")
    if not result.valid:
        raise ValueError("O corte não passou na validação e não foi aplicado.")
    pos_name, neg_name = side_names(result.plane)
    a = Part(name=f"{part.name} - {pos_name}", mesh=result.positive, color=part.color, source="corte por plano",
             colors=part.colors)
    b = Part(name=f"{part.name} - {neg_name}", mesh=result.negative,
             color=palette_color(len(doc.parts)), source="corte por plano", colors=part.colors)
    parts = []
    for p in doc.parts:
        parts.extend([a, b] if p.id == part_id else [p])
    record = {
        "peca": part.name,
        "plano": result.plane.to_dict(),
        "resultado": [a.name, b.name],
        "verificacoes": {c.label: c.ok for c in result.checks},
    }
    joint = {"id": new_id(), "a": a.id, "b": b.id, "plano": result.plane.to_dict(), "encaixe": None}
    state = (doc.state.with_parts(parts).with_cuts(list(doc.state.cuts) + [record])
             .with_joints(_drop_joints(doc.state, [part_id]) + [joint]))
    doc.apply(f"Cortar {part.name}", state, {"corte": record})
    return a.id, b.id


# ------------------------------------------------------------------ encaixes
def joint_label(state, joint: dict) -> str:
    a, b = state.part(joint["a"]), state.part(joint["b"])
    return f"{a.name if a else '?'} ↔ {b.name if b else '?'}"


def joint_base_meshes(state, joint: dict) -> dict:
    out = {}
    for pid in (joint["a"], joint["b"]):
        p = state.part(pid)
        out[pid] = p.base_mesh if p.base_mesh is not None else p.mesh
    return out


def analyze_joint(state, joint_id: str):
    """FASE 1 (pesado: segundo plano). Analisa a superfície de contato sem os encaixes."""
    from ..connectors.contact import analyze_contact
    joint = next(j for j in state.joints if j["id"] == joint_id)
    meshes = joint_base_meshes(state, joint)
    return analyze_contact(meshes[joint["a"]], meshes[joint["b"]], joint["plano"]["origem"],
                           joint["plano"]["normal"])


def suggest_connectors(state, joint_id: str, analysis, base):
    """Sugestões já testadas de verdade (pesado: segundo plano).

    Cada sugestão geométrica é gerada e validada; as que reprovariam (por exemplo,
    um pino reto entrando num braço inclinado e furando a parede) são descartadas.
    """
    from ..connectors.suggest import suggest
    found, message = suggest(analysis, base)
    ok = []
    for s in found:
        try:
            if build_connectors(state, joint_id, s.config).valid:
                ok.append(s)
        except Exception:  # noqa: BLE001
            continue
    if found and not ok:
        message = ("Nenhuma das opções passou na validação: a peça é fina ou inclinada demais neste ponto. "
                   "Tente mover o corte para uma região mais grossa.")
    for i, s in enumerate(ok):
        s.recommended = i == 0
    if ok and len(ok) < len(found):
        ok[0].reason += " (Algumas opções foram descartadas porque enfraqueceriam a peça.)"
    return ok, message


def build_connectors(state, joint_id: str, config):
    """FASES 3 e 4 (pesado): gera e valida, sem alterar o projeto."""
    from ..connectors.builder import build_joint
    joints = state.valid_joints()
    joint = next(j for j in joints if j["id"] == joint_id)
    bases = {}
    for j in joints:
        for pid in (j["a"], j["b"]):
            p = state.part(pid)
            bases[pid] = p.base_mesh if p.base_mesh is not None else p.mesh
    return build_joint(bases, joints, joint, config)


def state_with_connectors(state, joint_id: str, config, build):
    """Novo estado com o resultado validado aplicado (sem tocar no histórico)."""
    joints = [({**j, "encaixe": config.to_dict()} if j["id"] == joint_id else j) for j in state.joints]
    for pid, mesh in build.meshes.items():
        p = state.part(pid)
        base = p.base_mesh if p.base_mesh is not None else p.mesh
        state = state.replace_part(pid, p.with_(mesh=mesh, base_mesh=base))
    return state.with_joints(joints)


def apply_connectors(doc: Document, joint_id: str, config, build) -> None:
    """Aplica um resultado já validado (aprovação do usuário)."""
    if not build.valid:
        raise ValueError("Os encaixes não passaram na validação e não foram aplicados.")
    state = state_with_connectors(doc.state, joint_id, config, build)
    joint = next(j for j in state.joints if j["id"] == joint_id)
    kinds = ", ".join(sorted({c.kind for c in config.connectors}))
    doc.apply(f"Encaixes em {joint_label(state, joint)}", state,
              {"junta": joint_id, "tipos": kinds, "quantidade": len(config.connectors),
               "perfil": config.profile, "folga_mm": config.clearance})


def build_many(state, items):
    """Gera e valida várias ligações em sequência (pesado: segundo plano).

    Cada ligação aprovada entra no estado antes da próxima, porque uma peça pode ter
    encaixes em mais de uma ligação (o corpo liga com cabeça, braços e pernas).
    Devolve (estado final só com as aprovadas, {junta: resultado}).
    """
    results = {}
    for jid, cfg in items:
        build = build_connectors(state, jid, cfg)
        results[jid] = build
        if build.valid:
            state = state_with_connectors(state, jid, cfg, build)
    return state, results


def apply_many(doc: Document, final_state, applied: list[str]) -> None:
    """Aplica de uma vez (um passo do histórico) o estado gerado por ``build_many``."""
    if not applied:
        raise ValueError("Nenhuma ligação aprovada para aplicar.")
    labels = [joint_label(final_state, next(j for j in final_state.joints if j["id"] == jid)) for jid in applied]
    title = f"Encaixes em {labels[0]}" if len(labels) == 1 else f"Encaixes em {len(labels)} ligações"
    doc.apply(title, final_state, {"ligacoes": labels})


def remove_connectors(doc: Document, joint_id: str) -> None:
    """Remove os encaixes de uma junta, reconstruindo as peças a partir da malha base."""
    from ..connectors.builder import rebuild_manifold
    from ..connectors.shapes import to_trimesh
    state = doc.state
    joints = [({**j, "encaixe": None} if j["id"] == joint_id else j) for j in state.joints]
    joint = next(j for j in joints if j["id"] == joint_id)
    valid = [j for j in joints if j["a"] in {p.id for p in state.parts} and j["b"] in {p.id for p in state.parts}]
    for pid in (joint["a"], joint["b"]):
        p = state.part(pid)
        if p.base_mesh is None:
            continue
        still = any(j.get("encaixe") and pid in (j["a"], j["b"]) for j in valid)
        if still:
            mesh = to_trimesh(rebuild_manifold(p.base_mesh, pid, valid))
            state = state.replace_part(pid, p.with_(mesh=mesh))
        else:
            state = state.replace_part(pid, p.with_(mesh=p.base_mesh, base_mesh=None))
    doc.apply(f"Remover encaixes de {joint_label(state, joint)}", state.with_joints(joints))


# ------------------------------------------------------------- separar em partes
def apply_split(doc: Document, part_id: str, result) -> list[str]:
    """Troca a peça pelas peças pintadas num único passo do histórico (Ctrl+Z desfaz tudo)."""
    part = doc.state.part(part_id)
    if part is None:
        raise ValueError("Peça não encontrada")
    if not result.valid:
        raise ValueError("A separação não passou na verificação e não foi aplicada.")
    new_parts, by_name = [], {}
    for name, mesh, color in result.pieces:
        p = Part(name=name, mesh=mesh, color=tuple(float(c) for c in color), source="separar em partes",
                 colors=part.colors)
        new_parts.append(p)
        by_name[name] = p.id
    parts = []
    for p in doc.parts:
        parts.extend(new_parts if p.id == part_id else [p])
    joints = _drop_joints(doc.state, [part_id])
    records = []
    for a, b, plane in result.joints:
        if a in by_name and b in by_name:
            joints.append({"id": new_id(), "a": by_name[a], "b": by_name[b], "plano": plane, "encaixe": None})
            records.append({"peca": part.name, "plano": plane, "resultado": [a, b], "modo": "partes pintadas"})
    state = doc.state.with_parts(parts).with_cuts(list(doc.state.cuts) + records).with_joints(joints)
    doc.apply(f"Separar {part.name} em partes", state, {"pecas": [n for n, _, _ in result.pieces]})
    return [p.id for p in new_parts]


# ------------------------------------------------------------ bases e totens
BASE_SOURCE = "base/totem"


def compute_base(spec, figure: Part | None = None):
    """Gera a base (pesado: rodar em segundo plano). Lança BaseError.

    ``figure``: peça que fica em cima (rebaixo/pinos com o formato dos pés)."""
    from ..bases.base_builder import build_base

    if figure is None:
        return build_base(spec)
    source = figure.fit_source if figure.fit_source is not None else figure.mesh
    return build_base(spec, source, figure_had_holes=figure.fit_source is not None)


def base_target(doc: Document, spec) -> Part | None:
    part = doc.state.part(spec.target_id) if getattr(spec, "target_id", None) else None
    return None if part is None or is_base_part(part) else part


def is_base_part(part: Part | None) -> bool:
    return bool(part is not None and part.params and part.params.get("tipo") == "base")


def base_spec_of(part: Part):
    from ..bases.base_builder import BaseSpec

    return BaseSpec.from_dict(part.params["spec"])


def apply_base(doc: Document, result, name: str | None = None, replace_id: str | None = None) -> str:
    """Adiciona a base como peça nova ou substitui uma base existente (edição). Retorna o id."""
    params = {"tipo": "base", "spec": result.spec.to_dict()}
    record = {"forma": result.spec.shape, "textos": [t.text for t in result.spec.texts],
              "volume_mm3": round(result.volume, 3)}
    state = doc.state
    figure = base_target(doc, result.spec)
    if figure is not None and result.figure_mesh is not None:
        record["encaixe"] = list(result.fit_notes)
        source = figure.fit_source if figure.fit_source is not None else figure.mesh
        if result.figure_holes:
            base_mesh = figure.base_mesh
            if base_mesh is not None and result.figure_cuts is not None:
                from ..bases.base_builder import from_trimesh, to_trimesh
                base_mesh = to_trimesh(from_trimesh(base_mesh) - result.figure_cuts)
            figure = figure.with_(mesh=result.figure_mesh, base_mesh=base_mesh, fit_source=source)
        else:  # os pinos foram desligados: o boneco volta sem furos
            figure = figure.with_(mesh=source, fit_source=None)
        state = state.replace_part(figure.id, figure)
    old = state.part(replace_id) if replace_id else None
    if old is not None:
        part = old.with_(mesh=result.mesh, base_mesh=None, params=params, name=name or old.name)
        doc.apply(f"Editar {part.name}", state.replace_part(old.id, part), {"base": record})
        return part.id
    part = Part(name=name or result.spec.default_name(), mesh=result.mesh, color=doc.next_color(),
                source=BASE_SOURCE, params=params)
    doc.apply(f"Criar {part.name}", state.with_parts(list(state.parts) + [part]), {"base": record})
    return part.id
