import os
import sys

import numpy as np
import pytest
import trimesh

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.environ.setdefault("QT_API", "pyside6")
# perfis de tolerância do usuário vão para uma pasta temporária durante os testes
import tempfile  # noqa: E402
os.environ["PARTSMAKER3D_CONFIG"] = tempfile.mkdtemp(prefix="pm3d_cfg_")


@pytest.fixture(scope="session")
def models(tmp_path_factory):
    """Gera os modelos de teste (geometria real) uma vez por sessão."""
    import make_test_models

    d = tmp_path_factory.mktemp("modelos")
    make_test_models.main(str(d))
    return d


@pytest.fixture
def sphere():
    return trimesh.creation.icosphere(subdivisions=3, radius=10.0)


@pytest.fixture
def holed_sphere(sphere):
    faces = np.delete(sphere.faces, [10, 200, 500], axis=0)
    return trimesh.Trimesh(sphere.vertices.copy(), faces, process=False)
