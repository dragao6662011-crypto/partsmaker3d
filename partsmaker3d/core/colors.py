"""Cores do arquivo importado (textura, cor por vértice/face, materiais, 3MF pintado).

A geometria das peças é sempre limpa (sem texturas) para a análise e o reparo
funcionarem. As cores ficam guardadas à parte, numa ``ColorProbe``: os
triângulos originais e a cor de cada um. Para saber a cor de qualquer malha
derivada (corrigida, subdividida, cortada, girada), procura-se o triângulo
original mais próximo de cada face. Assim as cores sobrevivem ao reparo e às
transformações sem precisar acompanhar índice de face em cada operação.
"""
from __future__ import annotations

import io
import json
import logging
import re
import zipfile
from dataclasses import dataclass

import numpy as np
import trimesh
from scipy.spatial import cKDTree

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ColorProbe:
    triangles: np.ndarray  # (F, 3, 3) float32, nas mesmas coordenadas da peça
    rgb: np.ndarray  # (F, 3) uint8

    def __len__(self) -> int:
        return len(self.rgb)

    def transformed(self, matrix) -> "ColorProbe":
        m = np.asarray(matrix, float)
        t = self.triangles.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]
        return ColorProbe(t.reshape(-1, 3, 3).astype(np.float32), self.rgb)

    def distinct_colors(self, tol: int = 12) -> int:
        q = (self.rgb.astype(np.int32) // max(tol, 1))
        return len(np.unique(q, axis=0))

    def face_colors(self, mesh: trimesh.Trimesh, k: int = 8, chunk: int = 60000) -> np.ndarray:
        """Cor (uint8 RGB) de cada face de ``mesh``: a do triângulo original mais próximo do centro da face."""
        pts = np.asarray(mesh.triangles_center, dtype=np.float64)
        tris = self.triangles.astype(np.float64)
        cent = tris.mean(axis=1)
        tree = cKDTree(cent)
        k = int(min(k, len(cent)))
        out = np.empty((len(pts), 3), np.uint8)
        for s in range(0, len(pts), chunk):
            p = pts[s:s + chunk]
            _, idx = tree.query(p, k=k)
            idx = np.asarray(idx).reshape(len(p), k)
            cand = tris[idx.ravel()]
            closest = trimesh.triangles.closest_point(cand, np.repeat(p, k, axis=0))
            d = np.linalg.norm(closest - np.repeat(p, k, axis=0), axis=1).reshape(len(p), k)
            best = idx[np.arange(len(p)), np.argmin(d, axis=1)]
            out[s:s + chunk] = self.rgb[best]
        return out

    def display_colors(self, mesh: trimesh.Trimesh) -> np.ndarray:
        """Cor de cada face só para mostrar na tela (rápido: face idêntica ou o centro mais próximo)."""
        n = len(mesh.faces)
        if n == len(self.rgb) and n:
            cen = np.asarray(mesh.triangles_center[:: max(n // 200, 1)], np.float64)
            ref = self.triangles[:: max(n // 200, 1)].astype(np.float64).mean(axis=1)
            if np.allclose(cen, ref, atol=1e-4 * max(float(np.ptp(ref)), 1.0)):
                return self.rgb
        tree = cKDTree(self.triangles.astype(np.float64).mean(axis=1))
        _, idx = tree.query(np.asarray(mesh.triangles_center, np.float64), workers=-1)
        return self.rgb[idx]

    # ------------------------------------------------- gravação no projeto
    def to_arrays(self) -> dict:
        return {"tri": self.triangles, "rgb": self.rgb}

    @staticmethod
    def from_arrays(tri, rgb) -> "ColorProbe":
        return ColorProbe(np.asarray(tri, np.float32).reshape(-1, 3, 3), np.asarray(rgb, np.uint8).reshape(-1, 3))


def merge_probes(probes) -> "ColorProbe | None":
    probes = [p for p in probes if p is not None and len(p)]
    if not probes:
        return None
    if len(probes) == 1:
        return probes[0]
    return ColorProbe(np.concatenate([p.triangles for p in probes]), np.concatenate([p.rgb for p in probes]))


# --------------------------------------------------------------- leitura
def _srgb_u8(rgba) -> np.ndarray:
    a = np.asarray(rgba)
    if a.dtype.kind == "f":
        a = np.clip(a * (255.0 if a.max() <= 1.0 else 1.0), 0, 255)
    return a[..., :3].astype(np.uint8)


def _material_color(material) -> np.ndarray | None:
    for attr in ("baseColorFactor", "main_color", "diffuse"):
        c = getattr(material, attr, None)
        if c is not None:
            c = np.asarray(c, float).ravel()
            if c.size >= 3:
                if attr == "baseColorFactor" and c.max() <= 1.0:
                    c = c * 255.0
                return np.clip(c[:3], 0, 255).astype(np.uint8)
    return None


def _material_image(material):
    for attr in ("baseColorTexture", "image"):
        img = getattr(material, attr, None)
        if img is not None:
            return img
    return None


def geometry_face_colors(geom: trimesh.Trimesh) -> np.ndarray | None:
    """Cor de cada face lida do arquivo, ou None se o arquivo não tem cor útil."""
    vis = getattr(geom, "visual", None)
    if vis is None:
        return None
    n = len(geom.faces)
    try:
        kind = vis.kind
    except Exception:  # noqa: BLE001
        kind = None
    try:
        if kind == "texture":
            mat = getattr(vis, "material", None)
            img = _material_image(mat) if mat is not None else None
            uv = getattr(vis, "uv", None)
            if img is not None and uv is not None and len(uv) == len(geom.vertices):
                # amostra a textura no centro da face e nos pontos médios em direção aos vértices
                fuv = np.asarray(uv, float)[geom.faces]  # (n,3,2)
                c = fuv.mean(axis=1)
                samples = [c] + [(c * 2 + fuv[:, i]) / 3 for i in range(3)]
                img = img.convert("RGBA") if hasattr(img, "convert") else img
                cols = np.stack([trimesh.visual.color.uv_to_color(s, img)[:, :3] for s in samples]).astype(float)
                rgb = np.median(cols, axis=0)
                fac = getattr(mat, "baseColorFactor", None)
                if fac is not None:
                    f = np.asarray(fac, float).ravel()[:3]
                    rgb = rgb * (f if f.max() <= 1.0 else f / 255.0)
                return np.clip(rgb, 0, 255).astype(np.uint8)
            mc = _material_color(mat) if mat is not None else None
            if mc is not None:
                return np.tile(mc, (n, 1))
            return None
        if kind == "face":
            fc = _srgb_u8(vis.face_colors)
            return fc if len(fc) == n else None
        if kind == "vertex":
            vc = _srgb_u8(vis.vertex_colors).astype(float)
            if len(vc) != len(geom.vertices):
                return None
            # a cor do vértice mais parecido com os outros dois (não a média): na fronteira entre
            # duas cores a face fica com uma delas em vez de uma cor misturada que não existe no modelo
            fv = vc[geom.faces]  # (n,3,3)
            d = np.linalg.norm(fv[:, :, None, :] - fv[:, None, :, :], axis=3).sum(axis=2)
            return fv[np.arange(n), np.argmin(d, axis=1)].astype(np.uint8)
    except Exception:  # noqa: BLE001 - arquivo com cor estranha: segue sem cor
        log.exception("Não foi possível ler as cores de uma malha")
    return None


def probe_from_geometry(geom: trimesh.Trimesh, transform=None) -> ColorProbe | None:
    rgb = geometry_face_colors(geom)
    if rgb is None or len(rgb) != len(geom.faces) or len(rgb) == 0:
        return None
    tri = np.asarray(geom.vertices, np.float64)[np.asarray(geom.faces)]
    if transform is not None:
        m = np.asarray(transform, float)
        tri = (tri.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]).reshape(-1, 3, 3)
    return ColorProbe(tri.astype(np.float32), np.asarray(rgb, np.uint8))


def has_color(probe: ColorProbe | None) -> bool:
    """Só vale a pena usar as cores se houver pelo menos duas bem diferentes."""
    if probe is None or len(probe) == 0:
        return False
    return probe.distinct_colors(tol=40) >= 2


# ------------------------------------------------------------------ 3MF
_NS = {
    "m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02",
    "mat": "http://schemas.microsoft.com/3dmanufacturing/material/2015/02",
    "p": "http://schemas.microsoft.com/3dmanufacturing/production/2015/06",
}
DEFAULT_FILAMENTS = ["#E8E8E8", "#3A78D8", "#E0C050", "#D04040", "#40A050", "#E07A30", "#8A50C8",
                     "#303030", "#F0A0C0", "#40C0C0"]


def _hex_rgb(s: str) -> np.ndarray:
    s = s.strip().lstrip("#")
    if len(s) < 6:
        return np.array([200, 200, 200], np.uint8)
    return np.array([int(s[i:i + 2], 16) for i in (0, 2, 4)], np.uint8)


def _matrix(text: str | None) -> np.ndarray:
    m = np.eye(4)
    if text:
        v = [float(x) for x in text.split()]
        if len(v) == 12:
            m[:3, :3] = np.array(v[:9]).reshape(3, 3).T
            m[:3, 3] = v[9:12]
    return m


def paint_state(code: str) -> int:
    """Estado (extrusora) de um triângulo pintado no fatiador (atributo paint_color/mmu_segmentation).

    O texto codifica uma árvore de subdivisão lida de trás para frente, em
    dígitos hexadecimais. Para triângulos subdivididos devolve o estado que
    cobre a maior área.
    """
    nib = [int(c, 16) for c in reversed(code.strip()) if c in "0123456789abcdefABCDEF"]
    pos = 0
    area: dict[int, float] = {}

    def node(weight: float):
        nonlocal pos
        if pos >= len(nib):
            return
        c = nib[pos]
        pos += 1
        split = c & 3
        if split:
            kids = split + 1
            for _ in range(kids):
                node(weight / kids)
            return
        st = c >> 2
        if st == 3 and pos < len(nib):
            st = nib[pos] + 3
            pos += 1
        area[st] = area.get(st, 0.0) + weight

    node(1.0)
    return max(area, key=area.get) if area else 0


def _filament_colors(zf: zipfile.ZipFile) -> list[np.ndarray]:
    names = set(zf.namelist())
    for cfg in ("Metadata/project_settings.config",):
        if cfg in names:
            try:
                data = json.loads(zf.read(cfg).decode("utf-8", "replace"))
                cols = data.get("filament_colour") or data.get("filament_color")
                if cols:
                    return [_hex_rgb(c) for c in cols]
            except Exception:  # noqa: BLE001
                pass
    for cfg in ("Metadata/Slic3r_PE.config", "Metadata/Prusa_Slicer.config"):
        if cfg in names:
            txt = zf.read(cfg).decode("utf-8", "replace")
            m = re.search(r"extruder_colour\s*=\s*(.+)", txt)
            if m:
                return [_hex_rgb(c) for c in m.group(1).replace('"', "").split(";") if c.strip()]
    return [_hex_rgb(c) for c in DEFAULT_FILAMENTS]


def probe_from_3mf(data: bytes) -> ColorProbe | None:
    """Cores de um 3MF: materiais/grupos de cor do padrão e pintura multicor do Bambu/Orca/Prusa."""
    from lxml import etree

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return None
    names = zf.namelist()
    root_name = next((n for n in names if n.lower() == "3d/3dmodel.model"), None)
    if root_name is None:
        return None
    filaments = _filament_colors(zf)
    docs: dict[str, object] = {}

    def doc(path: str):
        path = path.lstrip("/")
        if path not in docs:
            real = next((n for n in names if n.lower() == path.lower()), None)
            docs[path] = etree.fromstring(zf.read(real)) if real else None
        return docs[path]

    def resources(path: str):
        d = doc(path)
        objs, colors = {}, {}
        if d is None:
            return objs, colors
        for el in d.iter():
            tag = etree.QName(el).localname
            if tag == "object":
                objs[el.get("id")] = el
            elif tag == "basematerials":
                colors[el.get("id")] = [_hex_rgb(b.get("displaycolor", "#C8C8C8")) for b in el
                                        if etree.QName(b).localname == "base"]
            elif tag == "colorgroup":
                colors[el.get("id")] = [_hex_rgb(c.get("color", "#C8C8C8")) for c in el
                                        if etree.QName(c).localname == "color"]
        return objs, colors

    cache: dict[str, tuple] = {}
    tris_all, rgb_all = [], []
    painted = [False]

    def emit(path: str, oid: str, matrix: np.ndarray, depth: int = 0):
        if depth > 16:
            return
        if path not in cache:
            cache[path] = resources(path)
        objs, colors = cache[path]
        obj = objs.get(oid)
        if obj is None:
            return
        opid, opindex = obj.get("pid"), obj.get("pindex")
        for child in obj:
            tag = etree.QName(child).localname
            if tag == "mesh":
                verts = []
                for v in child.iter("{*}vertex"):
                    verts.append((float(v.get("x")), float(v.get("y")), float(v.get("z"))))
                verts = np.asarray(verts, float)
                faces, rgb, mesh_painted = [], [], False
                for t in child.iter("{*}triangle"):
                    faces.append((int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))))
                    code = t.get("paint_color") or t.get("{http://schemas.slic3r.org/3mf/2017/06}mmu_segmentation") \
                        or t.get("slic3rpe:mmu_segmentation")
                    pid, p1 = t.get("pid", opid), t.get("p1", opindex)
                    if code:
                        painted[0] = mesh_painted = True
                        st = paint_state(code)
                        rgb.append(filaments[(st - 1) % len(filaments)] if st > 0 else filaments[0])
                    elif pid is not None and pid in colors and colors[pid]:
                        i = int(p1 or 0)
                        rgb.append(colors[pid][min(i, len(colors[pid]) - 1)])
                    else:
                        rgb.append(None)
                if not faces or len(verts) == 0:
                    continue
                f = np.asarray(faces, int)
                if all(c is None for c in rgb):
                    rgb = [filaments[0]] * len(f)
                # sem pintura = filamento padrão do objeto (1º); sem material = cor mais comum dos outros
                fill = filaments[0] if mesh_painted else next(c for c in rgb if c is not None)
                rgb = np.asarray([fill if c is None else c for c in rgb], np.uint8)
                tri = verts[f]
                tri = (tri.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]).reshape(-1, 3, 3)
                tris_all.append(tri)
                rgb_all.append(rgb)
            elif tag == "components":
                for comp in child:
                    if etree.QName(comp).localname != "component":
                        continue
                    cpath = comp.get("{%s}path" % _NS["p"]) or path
                    emit(cpath, comp.get("objectid"), matrix @ _matrix(comp.get("transform")), depth + 1)

    root = doc(root_name)
    if root is None:
        return None
    for item in root.iter("{*}item"):
        ipath = item.get("{%s}path" % _NS["p"]) or root_name
        emit(ipath, item.get("objectid"), _matrix(item.get("transform")))
    if not tris_all:
        return None
    probe = ColorProbe(np.concatenate(tris_all).astype(np.float32), np.concatenate(rgb_all).astype(np.uint8))
    log.info("3MF: %d triângulos com cor (%s)", len(probe), "pintura multicor" if painted[0] else "materiais")
    return probe
