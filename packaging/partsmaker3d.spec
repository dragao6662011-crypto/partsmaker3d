# PyInstaller: gera a pasta "PartsMaker3D" com PartsMaker3D.exe (não precisa de Python instalado).
# Uso (na raiz do projeto):  pyinstaller --noconfirm packaging/partsmaker3d.spec
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [(os.path.join(ROOT, "assets"), "assets")]
datas += collect_data_files("trimesh")
datas += collect_data_files("pyvista")
binaries = collect_dynamic_libs("manifold3d") + collect_dynamic_libs("onnxruntime")
if not os.path.exists(os.path.join(ROOT, "assets", "models", "mobile_sam_encoder.onnx")):
    print("AVISO: modelo da IA ausente (assets/models); o executável sai sem o Clique IA")
hidden = (
    collect_submodules("partsmaker3d")
    + collect_submodules("pyvista")
    + collect_submodules("pyvistaqt")
    + collect_submodules("vtkmodules")
    + collect_submodules("trimesh", filter=lambda n: ".viewer" not in n)
    + collect_submodules("fontTools.ttLib.tables")  # tabelas da fonte são importadas sob demanda
    + ["fontTools.ttLib", "fontTools.pens.basePen", "fontTools.pens.boundsPen"]
    + ["manifold3d", "onnxruntime", "scipy.sparse.csgraph", "scipy.spatial", "lxml.etree", "networkx", "matplotlib.path"]
)

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=[
        "tkinter", "IPython", "pandas", "cryptography", "gi", "sphinx", "docutils", "mypy", "jupyter",
        "notebook", "trame", "pytest", "PyQt5", "PyQt6", "torch", "onnx", "onnxruntime.quantization",
        "onnxruntime.transformers", "onnxruntime.tools",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
        "PySide6.Qt3DCore", "PySide6.QtQuick3D", "PySide6.QtMultimedia", "PySide6.QtPdf",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = os.path.join(ROOT, "packaging", "app.ico")
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PartsMaker3D",
    console=False,
    icon=icon if os.path.exists(icon) else None,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="PartsMaker3D", upx=False)
