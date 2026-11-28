import json
import os

import numpy as np
import trimesh

from partsmaker3d.core.mesh_export import check_for_export, export_combined, export_project_folder, safe_filename
from partsmaker3d.core.mesh_import import load_model
from partsmaker3d.project import operations as ops
from partsmaker3d.project.document import Document


def make_doc(path):
    doc = Document()
    r = load_model(str(path))
    o = ops.ImportOptions()
    ops.apply_import(doc, r, o, ops.prepare_import(r, o))
    return doc


def test_safe_filename():
    assert safe_filename("Braço Esquerdo") == "braco_esquerdo"
    assert safe_filename("CON") == "peca"
    assert safe_filename("???") == "peca"


def test_export_folder_structure_and_scale(tmp_path, models):
    doc = make_doc(models / "pecas_separadas.obj")
    ops.split_part_components(doc, doc.parts[0].id)
    ops.rename_part(doc, doc.parts[0].id, "Corpo")
    info = export_project_folder(doc, doc.parts, str(tmp_path), "Projeto Funko")
    root = tmp_path / "Projeto_Funko"
    assert os.path.isfile(root / "Pecas" / "corpo.stl")
    assert os.path.isfile(root / "Original" / "pecas_separadas.obj")
    manifest = json.loads((root / "Projeto" / "projeto_parts.json").read_text("utf-8"))
    assert manifest["exportacao"]["unidade"] == "mm" and len(manifest["pecas"]) == 3
    for part, f in zip(doc.parts, info["pieces"]):
        back = trimesh.load(f)
        assert back.is_watertight  # abre num fatiador como sólido fechado
        assert np.allclose(back.extents, part.extents, atol=1e-3)  # escala exata em mm


def test_check_and_combined_3mf(tmp_path, holed_sphere, sphere):
    from partsmaker3d.core.part import Part
    parts = [Part("ok", sphere), Part("furada", holed_sphere)]
    checks = check_for_export(parts)
    assert [c.ok for c in checks] == [True, False]
    out = export_combined(parts[:1], str(tmp_path / "tudo.3mf"))
    back = trimesh.load(out, force="mesh")
    assert np.allclose(back.extents, sphere.extents, atol=1e-3)
