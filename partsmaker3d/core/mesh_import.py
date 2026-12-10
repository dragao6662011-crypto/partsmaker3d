"""Importação de modelos 3D (STL, OBJ, GLB, GLTF, PLY, 3MF).

A importação faz somente leitura e diagnóstico. Nenhuma correção, mudança de
escala ou de orientação é aplicada aqui: tudo isso é oferecido ao usuário,
que decide no assistente de importação.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

import numpy as np
import trimesh

from .colors import ColorProbe, has_color, probe_from_3mf, probe_from_geometry

log = logging.getLogger(__name__)

SUPPORTED_FORMATS = {
    "stl": "STL",
    "obj": "OBJ (Wavefront)",
    "glb": "GLB (glTF binário)",
    "gltf": "glTF",
    "ply": "PLY",
    "3mf": "3MF",
}

FILE_FILTER = (
    "Modelos 3D (*.stl *.obj *.glb *.gltf *.ply *.3mf);;"
    "STL (*.stl);;OBJ (*.obj);;GLB/glTF (*.glb *.gltf);;PLY (*.ply);;3MF (*.3mf);;Todos (*.*)"
)

# Formatos cuja convenção de eixo vertical é Y (glTF define isso na especificação).
Y_UP_FORMATS = {"glb", "gltf"}


class ImportError_(Exception):
    """Erro de importação com mensagem pronta para o usuário."""


@dataclass
class ImportedMesh:
    name: str
    mesh: trimesh.Trimesh
    colors: ColorProbe | None = None  # cores do arquivo (textura, cor por vértice, 3MF pintado)


@dataclass
class ImportResult:
    path: str
    format: str
    meshes: list[ImportedMesh]
    raw_bytes: bytes | None
    up_axis_guess: str = "Z"
    up_axis_reason: str = ""
    scale_hint: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def bounds(self) -> np.ndarray:
        lo = np.min([m.mesh.bounds[0] for m in self.meshes], axis=0)
        hi = np.max([m.mesh.bounds[1] for m in self.meshes], axis=0)
        return np.array([lo, hi])

    @property
    def extents(self) -> np.ndarray:
        b = self.bounds
        return b[1] - b[0]

    @property
    def has_colors(self) -> bool:
        return any(m.colors is not None for m in self.meshes)

    @property
    def face_count(self) -> int:
        return int(sum(len(m.mesh.faces) for m in self.meshes))

    @property
    def vertex_count(self) -> int:
        return int(sum(len(m.mesh.vertices) for m in self.meshes))


def detect_format(path: str) -> str:
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext not in SUPPORTED_FORMATS:
        raise ImportError_(
            f"O formato “.{ext}” não é suportado. Use STL, OBJ, GLB, GLTF, PLY ou 3MF."
        )
    return ext


def _clean_geometry(geom: trimesh.Trimesh) -> trimesh.Trimesh:
    """Cópia só com geometria (sem texturas) e com vértices coincidentes unidos.

    Unir vértices na MESMA posição não altera a forma do objeto: apenas
    remove as "costuras" criadas por UV/normais em GLB/OBJ, que de outro modo
    pareceriam buracos na análise de malha.
    """
    mesh = trimesh.Trimesh(
        vertices=np.asarray(geom.vertices, dtype=np.float64).copy(),
        faces=np.asarray(geom.faces, dtype=np.int64).copy(),
        process=False,
        validate=False,
    )
    mesh.merge_vertices(merge_tex=True, merge_norm=True)
    return mesh


def _scene_meshes(scene: trimesh.Scene) -> list[ImportedMesh]:
    """Extrai cada malha da cena já com a transformação do nó aplicada."""
    out: list[ImportedMesh] = []
    used: dict[str, int] = {}
    for node_name in scene.graph.nodes_geometry:
        transform, geom_name = scene.graph[node_name]
        geom = scene.geometry.get(geom_name)
        if not isinstance(geom, trimesh.Trimesh) or len(geom.faces) == 0:
            continue
        probe = probe_from_geometry(geom, transform)
        mesh = _clean_geometry(geom)
        mesh.apply_transform(transform)
        base = str(node_name or geom_name or "Malha")
        n = used.get(base, 0)
        used[base] = n + 1
        out.append(ImportedMesh(name=base if n == 0 else f"{base} ({n + 1})", mesh=mesh,
                                colors=probe if has_color(probe) else None))
    return out


def load_model(path: str) -> ImportResult:
    """Carrega um arquivo e devolve as malhas + diagnóstico de orientação/escala."""
    if not os.path.isfile(path):
        raise ImportError_(f"Arquivo não encontrado: {path}")
    fmt = detect_format(path)
    log.info("Importando %s (formato %s)", path, fmt)
    try:
        loaded = trimesh.load(path, force="scene", process=False)
    except Exception as exc:  # noqa: BLE001 - trimesh lança vários tipos
        log.exception("Falha ao ler %s", path)
        raise ImportError_(f"Não foi possível ler o arquivo. Detalhe técnico: {exc}") from exc

    meshes = _scene_meshes(loaded) if isinstance(loaded, trimesh.Scene) else []
    if not meshes:
        raise ImportError_(
            "O arquivo não contém nenhuma malha com faces (pode ser só pontos ou linhas)."
        )

    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        raw = None

    if fmt == "3mf" and raw is not None and not any(m.colors for m in meshes):
        try:
            probe = probe_from_3mf(raw)
        except Exception:  # noqa: BLE001 - cor é um extra: nunca impede a importação
            log.exception("Falha ao ler as cores do 3MF")
            probe = None
        if has_color(probe):
            for m in meshes:
                m.colors = probe

    result = ImportResult(path=path, format=fmt, meshes=meshes, raw_bytes=raw)
    _diagnose_orientation(result)
    _diagnose_scale(result)
    log.info(
        "Importado: %d malha(s), %d faces, extensão %s",
        len(meshes), result.face_count, np.round(result.extents, 4).tolist(),
    )
    return result


def _diagnose_orientation(result: ImportResult) -> None:
    ext = result.extents
    if result.format in Y_UP_FORMATS:
        result.up_axis_guess = "Y"
        result.up_axis_reason = (
            "Arquivos GLB/glTF usam o eixo Y como “para cima”. "
            "Os fatiadores usam o eixo Z."
        )
    elif result.format == "obj" and ext[1] > ext[2] * 1.3:
        result.up_axis_guess = "Y"
        result.up_axis_reason = (
            "O modelo é mais alto no eixo Y do que no Z, o que costuma indicar "
            "exportação com Y para cima (comum em OBJ)."
        )
    else:
        result.up_axis_guess = "Z"
        result.up_axis_reason = "O modelo parece estar em pé (Z para cima), como os fatiadores esperam."


def _diagnose_scale(result: ImportResult) -> None:
    biggest = float(np.max(result.extents))
    if biggest < 10.0:
        result.scale_hint = (
            f"O modelo mede só {biggest:.3g} no maior lado. Se for interpretado em "
            "milímetros, ficará minúsculo. Modelos gerados por IA (como o Hunyuan3D) "
            "costumam vir sem unidade: defina a altura desejada ou a unidade do arquivo."
        )
    elif biggest > 2000.0:
        result.scale_hint = (
            f"O modelo mede {biggest:.4g} no maior lado. Em milímetros isso passa de 2 m. "
            "Confira se o arquivo não está em outra unidade."
        )
