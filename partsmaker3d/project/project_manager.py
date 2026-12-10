"""Salvar e abrir projetos (.pm3d).

Um arquivo .pm3d é um ZIP com:

    projeto.json          metadados (peças, unidades, histórico, tolerâncias...)
    original/<arquivo>    cópia exata do arquivo importado
    malhas/<id>.npz       geometria de cada peça (precisão total, float64)
    original_malhas/<id>.npz  malhas como foram lidas (antes de correções)

As malhas são guardadas em NumPy comprimido, sem nenhuma perda de precisão.
"""
from __future__ import annotations

import io
import json
import logging
import os
import zipfile

import numpy as np
import trimesh

from ..core.part import Part
from ..core.units import Unit
from .document import Document

log = logging.getLogger(__name__)

PROJECT_EXT = ".pm3d"
PROJECT_FILTER = "Projeto PartsMaker 3D (*.pm3d)"
FORMAT_VERSION = 1


class ProjectError(Exception):
    pass


def _mesh_bytes(mesh: trimesh.Trimesh) -> bytes:
    buf = io.BytesIO()
    np.savez_compressed(buf, vertices=np.asarray(mesh.vertices, dtype=np.float64),
                        faces=np.asarray(mesh.faces, dtype=np.int64))
    return buf.getvalue()


def _mesh_from_bytes(data: bytes) -> trimesh.Trimesh:
    with np.load(io.BytesIO(data), allow_pickle=False) as npz:
        return trimesh.Trimesh(vertices=npz["vertices"], faces=npz["faces"], process=False, validate=False)


def _color_keys(doc: Document) -> dict:
    """Cada conjunto de cores do arquivo é gravado uma vez só (várias peças costumam compartilhar)."""
    keys: dict[int, str] = {}
    for part in list(doc.parts) + list(doc.original_parts):
        if part.colors is not None and id(part.colors) not in keys:
            keys[id(part.colors)] = f"cores/{len(keys) + 1}.npz"
    return keys


def _colors_bytes(probe) -> bytes:
    buf = io.BytesIO()
    np.savez_compressed(buf, **probe.to_arrays())
    return buf.getvalue()


def _colors_from(zf, name, cache):
    if not name:
        return None
    if name not in cache:
        from ..core.colors import ColorProbe
        try:
            with np.load(io.BytesIO(zf.read(name)), allow_pickle=False) as npz:
                cache[name] = ColorProbe.from_arrays(npz["tri"], npz["rgb"])
        except Exception:  # noqa: BLE001 - cor é um extra: projeto abre mesmo sem ela
            log.exception("Cores do projeto ilegíveis: %s", name)
            cache[name] = None
    return cache[name]


def save_project(doc: Document, path: str) -> str:
    if not path.lower().endswith(PROJECT_EXT):
        path += PROJECT_EXT
    manifest = doc.manifest()
    manifest["formato_projeto"] = FORMAT_VERSION
    ckeys = _color_keys(doc)
    for entry, part in zip(manifest["pecas"], doc.parts):
        entry["malha"] = f"malhas/{part.id}.npz"
        if part.colors is not None:
            entry["cores"] = ckeys[id(part.colors)]
        if part.base_mesh is not None:
            entry["malha_base"] = f"malhas_base/{part.id}.npz"
        if part.fit_source is not None:
            entry["malha_sem_furos_base"] = f"malhas_sem_furos/{part.id}.npz"
    manifest["original"]["armazenado"] = (
        f"original/{doc.original.filename}" if doc.original.data and doc.original.filename else None
    )
    manifest["original_malhas"] = [
        {"id": p.id, "nome": p.name, "malha": f"original_malhas/{p.id}.npz",
         **({"cores": ckeys[id(p.colors)]} if p.colors is not None else {})} for p in doc.original_parts
    ]
    tmp = path + ".tmp"
    try:
        _write_zip(tmp, manifest, doc, ckeys)
    except BaseException:
        if os.path.exists(tmp):  # não deixa um arquivo pela metade para trás
            os.remove(tmp)
        raise
    os.replace(tmp, path)  # gravação atômica: um projeto antigo nunca fica corrompido
    doc.path = path
    doc.name = os.path.splitext(os.path.basename(path))[0]
    doc.dirty = False
    log.info("Projeto salvo em %s", path)
    return path


def _write_zip(tmp, manifest, doc, ckeys=None):
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("projeto.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        if manifest["original"]["armazenado"]:
            zf.writestr(manifest["original"]["armazenado"], doc.original.data,
                        compress_type=zipfile.ZIP_DEFLATED)
        for part in doc.parts:
            zf.writestr(f"malhas/{part.id}.npz", _mesh_bytes(part.mesh), compress_type=zipfile.ZIP_STORED)
        for part in doc.parts:
            if part.base_mesh is not None:
                zf.writestr(f"malhas_base/{part.id}.npz", _mesh_bytes(part.base_mesh),
                            compress_type=zipfile.ZIP_STORED)
        for part in doc.parts:
            if part.fit_source is not None:
                zf.writestr(f"malhas_sem_furos/{part.id}.npz", _mesh_bytes(part.fit_source),
                            compress_type=zipfile.ZIP_STORED)
        for part in doc.original_parts:
            zf.writestr(f"original_malhas/{part.id}.npz", _mesh_bytes(part.mesh),
                        compress_type=zipfile.ZIP_STORED)
        written = set()
        for part in list(doc.parts) + list(doc.original_parts):
            if part.colors is not None and ckeys and ckeys[id(part.colors)] not in written:
                written.add(ckeys[id(part.colors)])
                zf.writestr(ckeys[id(part.colors)], _colors_bytes(part.colors), compress_type=zipfile.ZIP_STORED)


def open_project(path: str) -> Document:
    try:
        return _open_project(path)
    except ProjectError:
        raise
    except Exception as exc:  # noqa: BLE001 - arquivo danificado ou incompleto
        log.exception("Projeto danificado: %s", path)
        raise ProjectError(f"O arquivo de projeto está danificado ou incompleto ({type(exc).__name__}: {exc}).") \
            from exc


def _open_project(path: str) -> Document:
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ProjectError(f"Não foi possível abrir o projeto: {exc}") from exc
    with zf:
        try:
            manifest = json.loads(zf.read("projeto.json").decode("utf-8"))
        except KeyError as exc:
            raise ProjectError("Arquivo de projeto inválido (projeto.json ausente).") from exc
        if int(manifest.get("formato_projeto", 0)) > FORMAT_VERSION:
            raise ProjectError("Este projeto foi salvo por uma versão mais nova do PartsMaker 3D.")

        doc = Document(manifest.get("nome") or os.path.splitext(os.path.basename(path))[0])
        doc.path = path
        doc.created = manifest.get("criado", doc.created)
        units = manifest.get("unidades", {})
        doc.display_unit = Unit.parse(units.get("exibicao", "mm"))
        orig = manifest.get("original", {})
        doc.original.filename = orig.get("arquivo")
        doc.original.path = orig.get("caminho")
        doc.original.format = orig.get("formato")
        doc.original.file_unit = Unit.parse(units.get("arquivo_original", "mm"))
        if orig.get("armazenado"):
            doc.original.data = zf.read(orig["armazenado"])
        doc.tolerances = manifest.get("tolerancias", doc.tolerances)
        doc.operations = manifest.get("historico", [])

        parts, ccache = [], {}
        for entry in manifest.get("pecas", []):
            mesh = _mesh_from_bytes(zf.read(entry["malha"]))
            parts.append(Part(
                name=entry.get("nome", "Peça"), mesh=mesh,
                color=tuple(entry.get("cor", (0.8, 0.8, 0.82))),
                visible=bool(entry.get("visivel", True)),
                source=entry.get("origem", "projeto"), id=entry["id"],
                base_mesh=_mesh_from_bytes(zf.read(entry["malha_base"])) if entry.get("malha_base") else None,
                params=entry.get("parametros"),
                fit_source=(_mesh_from_bytes(zf.read(entry["malha_sem_furos_base"]))
                            if entry.get("malha_sem_furos_base") else None),
                colors=_colors_from(zf, entry.get("cores"), ccache),
            ))
        originals = []
        for entry in manifest.get("original_malhas", []):
            originals.append(Part(name=entry.get("nome", "Original"),
                                  mesh=_mesh_from_bytes(zf.read(entry["malha"])),
                                  source="original", id=entry["id"],
                                  colors=_colors_from(zf, entry.get("cores"), ccache)))
    doc.original_parts = tuple(originals)
    state = doc.state.with_parts(parts).with_cuts(manifest.get("cortes", [])).with_joints(manifest.get("juntas", []))
    doc.history.reset(state, "Projeto aberto")
    doc.dirty = False
    log.info("Projeto aberto: %s (%d peças)", path, len(parts))
    return doc
