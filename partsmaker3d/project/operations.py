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
from ..core.part import Part, palette_color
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


def prepare_import(result: ImportResult, options: ImportOptions, color_offset: int = 0) -> ImportOutcome:
    """Executa o pipeline de importação sobre cópias (pesado: rodar em segundo plano)."""
    meshes = [(m.name, m.mesh) for m in result.meshes]
    factor = options.file_unit.to_mm
    if options.y_up_to_z_up:
        meshes = [(n, tf.rotated(m, tf.Y_UP_TO_Z_UP)) for n, m in meshes]
    if options.target_height_mm:
        lo = np.min([m.bounds[0] for _, m in meshes], axis=0)
        hi = np.max([m.bounds[1] for _, m in meshes], axis=0)
        height_file = float(hi[2] - lo[2])
        factor = tf.height_factor(height_file, options.target_height_mm)
    if factor != 1.0:
        meshes = [(n, tf.scaled(m, factor)) for n, m in meshes]

    repairs: list[RepairResult] = []
    parts = []
    for i, (name, mesh) in enumerate(meshes):
        if options.repair:
            rr = repair_mesh(mesh, options.repair_options, name)
            repairs.append(rr)
            mesh = rr.mesh
        parts.append(Part(name=name, mesh=mesh, color=palette_color(color_offset + i), source="importação"))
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
            Part(name=m.name, mesh=m.mesh, source="original") for m in result.meshes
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
    state = doc.state
    for pid, rr in changed.items():
        state = state.replace_part(pid, state.part(pid).with_(mesh=rr.mesh))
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
            source="componente desconectado",
        ))
    parts = []
    for p in doc.parts:
        parts.extend(new_parts if p.id == part_id else [p])
    doc.apply(f"Separar componentes de {part.name}", doc.state.with_parts(parts),
              {"peca": part.name, "componentes": len(pieces)})
    return len(pieces)


def _transformed(part: Part, fn) -> Part:
    mesh = fn(part.mesh)
    params = part.params
    if params and params.get("tipo") == "base":
        # base/totem continua editável se só foi movida; girada ou escalada vira malha comum
        delta = np.asarray(mesh.vertices) - np.asarray(part.mesh.vertices)
        if len(delta) and np.allclose(delta, delta[0], atol=1e-6):
            spec = dict(params["spec"])
            spec["center"] = [float(c + d) for c, d in zip(spec.get("center", (0, 0, 0)), delta[0])]
            params = {**params, "spec": spec}
        else:
            params = None
    return part.with_(mesh=mesh, params=params)


def _transform_parts(doc: Document, part_ids, label: str, fn, details=None) -> None:
    ids = set(part_ids)
    parts = [_transformed(p, fn) if p.id in ids else p for p in doc.parts]
    doc.apply(label, doc.state.with_parts(parts), details)


def scale_uniform(doc: Document, part_ids, factor: float, about=None) -> None:
    _transform_parts(doc, part_ids, f"Escala uniforme ×{factor:.4g}",
                     lambda m: tf.scaled(m, factor, about), {"fator": factor})


def scale_to_height(doc: Document, part_ids, target_height_mm: float) -> float:
    ids = set(part_ids)
    sel = [p for p in doc.parts if p.id in ids]
    lo = np.min([p.bounds[0] for p in sel], axis=0)
    hi = np.max([p.bounds[1] for p in sel], axis=0)
    factor = tf.height_factor(float(hi[2] - lo[2]), target_height_mm)
    _transform_parts(doc, ids, f"Definir altura {target_height_mm:g} mm",
                     lambda m: tf.scaled(m, factor, lo), {"altura_mm": target_height_mm, "fator": factor})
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
    _transform_parts(doc, ids, f"Girar {degrees:g}° em {axis.upper()}",
                     lambda mesh: tf.rotated(mesh, m), {"eixo": axis, "graus": degrees})


def place_on_floor(doc: Document) -> None:
    bounds = doc.state.bounds()
    if bounds is None:
        return
    m = tf.drop_to_floor_matrix(bounds)
    _transform_parts(doc, [p.id for p in doc.parts], "Apoiar na mesa",
                     lambda mesh: tf.rotated(mesh, m))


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
              doc.state.with_parts(p for p in doc.parts if p.id not in ids), {"pecas": names})


def restore_original(doc: Document) -> None:
    """Volta às malhas exatamente como foram lidas do arquivo (desfazível)."""
    if not doc.original_parts:
        return
    factor = doc.original.file_unit.to_mm
    parts = [Part(name=p.name, mesh=tf.scaled(p.mesh, factor) if factor != 1 else p.mesh,
                  color=palette_color(i), source="original") for i, p in enumerate(doc.original_parts)]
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
    a = Part(name=f"{part.name} - {pos_name}", mesh=result.positive, color=part.color, source="corte por plano")
    b = Part(name=f"{part.name} - {neg_name}", mesh=result.negative,
             color=palette_color(len(doc.parts)), source="corte por plano")
    parts = []
    for p in doc.parts:
        parts.extend([a, b] if p.id == part_id else [p])
    record = {
        "peca": part.name,
        "plano": result.plane.to_dict(),
        "resultado": [a.name, b.name],
        "verificacoes": {c.label: c.ok for c in result.checks},
    }
    state = doc.state.with_parts(parts).with_cuts(list(doc.state.cuts) + [record])
    doc.apply(f"Cortar {part.name}", state, {"corte": record})
    return a.id, b.id


# ------------------------------------------------------------ bases e totens
BASE_SOURCE = "base/totem"


def compute_base(spec):
    """Gera a base (pesado: rodar em segundo plano). Lança BaseError."""
    from ..bases.base_builder import build_base

    return build_base(spec)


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
    old = doc.state.part(replace_id) if replace_id else None
    if old is not None:
        part = old.with_(mesh=result.mesh, params=params, name=name or old.name)
        doc.apply(f"Editar {part.name}", doc.state.replace_part(old.id, part), {"base": record})
        return part.id
    part = Part(name=name or result.spec.default_name(), mesh=result.mesh, color=doc.next_color(),
                source=BASE_SOURCE, params=params)
    doc.apply(f"Criar {part.name}", doc.state.with_parts(list(doc.parts) + [part]), {"base": record})
    return part.id
