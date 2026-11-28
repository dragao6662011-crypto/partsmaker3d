"""Exportação de peças para impressão (STL, 3MF, OBJ).

Antes de exportar, ``check_for_export`` faz uma checagem final rápida de cada
peça. As unidades exportadas são sempre milímetros.
"""
from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass

import trimesh

from .mesh_validation import MeshReport, analyze_mesh

log = logging.getLogger(__name__)

EXPORT_FORMATS = {"stl": "STL (binário)", "3mf": "3MF", "obj": "OBJ"}


@dataclass
class ExportCheck:
    part_id: str
    name: str
    report: MeshReport

    @property
    def ok(self) -> bool:
        return self.report.printable

    def message(self) -> str:
        if self.ok:
            return f"“{self.name}”: pronta para o fatiador."
        problems = ", ".join(i.title.lower() for i in self.report.problems) or "malha não fechada"
        return f"“{self.name}”: {problems}."


def check_for_export(parts) -> list[ExportCheck]:
    return [ExportCheck(p.id, p.name, analyze_mesh(p.mesh, p.name)) for p in parts]


def safe_filename(name: str, fallback: str = "peca") -> str:
    """'Braço Esquerdo' -> 'braco_esquerdo' (seguro no Windows)."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    text = text[:80]
    reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
    if not text or text in reserved:
        text = fallback
    return text


def folder_name(name: str) -> str:
    """Nome de pasta legível e seguro: 'Projeto Funko' -> 'Projeto_Funko'."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:80]
    return text or "Projeto"


def unique_names(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for n in names:
        k = n
        i = seen.get(n, 0)
        if i:
            k = f"{n}_{i + 1}"
        seen[n] = i + 1
        out.append(k)
    return out


def export_mesh(mesh: trimesh.Trimesh, path: str, fmt: str | None = None) -> None:
    fmt = (fmt or os.path.splitext(path)[1].lstrip(".")).lower()
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"Formato de exportação não suportado: {fmt}")
    if fmt == "3mf":
        # 3MF assume milímetros por padrão.
        data = trimesh.exchange.export.export_mesh(mesh, file_type="3mf")
        with open(path, "wb") as fh:
            fh.write(data)
    else:
        mesh.export(path, file_type=fmt)


def export_parts(parts, folder: str, fmt: str = "stl") -> list[str]:
    """Exporta cada peça em um arquivo separado dentro de ``folder``."""
    os.makedirs(folder, exist_ok=True)
    names = unique_names([safe_filename(p.name) for p in parts])
    written = []
    for part, name in zip(parts, names):
        path = os.path.join(folder, f"{name}.{fmt}")
        export_mesh(part.mesh, path, fmt)
        written.append(path)
        log.info("Exportado %s", path)
    return written


def export_combined(parts, path: str, fmt: str | None = None) -> str:
    """Todas as peças num único arquivo (cada peça continua um corpo separado)."""
    fmt = (fmt or os.path.splitext(path)[1].lstrip(".")).lower()
    if fmt == "3mf":
        scene = trimesh.Scene()
        for name, p in zip(unique_names([safe_filename(p.name) for p in parts]), parts):
            scene.add_geometry(p.mesh, node_name=name, geom_name=name)
        scene.export(path, file_type="3mf")
    else:
        combined = trimesh.util.concatenate([p.mesh for p in parts])
        export_mesh(combined, path, fmt)
    return path


def export_project_folder(document, parts, dest: str, project_name: str, fmt: str = "stl") -> dict:
    """Cria a estrutura organizada:

    <dest>/<Projeto>/Original/<arquivo original>
    <dest>/<Projeto>/Pecas/<peca>.stl
    <dest>/<Projeto>/Projeto/projeto_parts.json
    """
    root = os.path.join(dest, folder_name(project_name))
    pieces_dir = os.path.join(root, "Pecas")
    files = export_parts(parts, pieces_dir, fmt)
    original_file = None
    orig = document.original
    if orig.data and orig.filename:
        os.makedirs(os.path.join(root, "Original"), exist_ok=True)
        original_file = os.path.join(root, "Original", orig.filename)
        with open(original_file, "wb") as fh:
            fh.write(orig.data)
    os.makedirs(os.path.join(root, "Projeto"), exist_ok=True)
    manifest = document.manifest()
    manifest["exportacao"] = {
        "formato": fmt,
        "unidade": "mm",
        "arquivos": [os.path.relpath(f, root).replace("\\", "/") for f in files],
    }
    manifest_path = os.path.join(root, "Projeto", "projeto_parts.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    return {"root": root, "pieces": files, "original": original_file, "manifest": manifest_path}
