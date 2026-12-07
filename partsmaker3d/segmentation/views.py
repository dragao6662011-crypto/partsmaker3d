"""Fotos do modelo de vários ângulos, sabendo qual face aparece em cada pixel.

Desenho feito só com numpy (não precisa de placa de vídeo nem de janela): projeção
ortográfica, z-buffer e sombreado simples. Cada vista devolve a imagem (para o
reconhecimento por IA) e o mapa "pixel -> face" para levar as máscaras de volta à malha.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import trimesh


@dataclass
class View:
    direction: np.ndarray  # para onde a câmera olha (unitário)
    right: np.ndarray
    up: np.ndarray
    center: np.ndarray  # centro do modelo
    scale: float  # pixels por mm
    size: int
    image: np.ndarray  # (size, size, 3) uint8
    face_id: np.ndarray  # (size, size) int32, -1 = fundo

    def project(self, points) -> np.ndarray:
        """Pontos 3D -> (coluna, linha) na imagem."""
        d = np.asarray(points, float) - self.center
        x = d @ self.right * self.scale + self.size / 2
        y = -(d @ self.up) * self.scale + self.size / 2
        return np.column_stack([x, y])

    def visible_faces(self) -> np.ndarray:
        f = self.face_id[self.face_id >= 0]
        return np.unique(f)


def view_directions(n_around: int = 8) -> list[np.ndarray]:
    """Câmeras em volta (um pouco de cima), mais uma de cima e duas de baixo em diagonal."""
    out = []
    for k in range(n_around):
        a = 2 * np.pi * k / n_around
        el = np.radians(15 if k % 2 == 0 else -10)
        out.append(np.array([np.cos(a) * np.cos(el), np.sin(a) * np.cos(el), np.sin(el)]))
    out.append(np.array([0.0, 0.25, 1.0]))  # de cima
    for a in (0.25 * np.pi, 1.25 * np.pi):
        out.append(np.array([np.cos(a) * 0.7, np.sin(a) * 0.7, -0.7]))
    # a câmera fica em +d e olha para -d
    return [-(v / np.linalg.norm(v)) for v in out]


def _basis(direction):
    d = np.asarray(direction, float)
    d = d / np.linalg.norm(d)
    up0 = np.array([0.0, 0.0, 1.0]) if abs(d[2]) < 0.95 else np.array([0.0, 1.0, 0.0])
    right = np.cross(d, up0)
    right /= np.linalg.norm(right)
    up = np.cross(right, d)
    return d, right, up


def render(mesh: trimesh.Trimesh, direction, size: int = 1024, margin: float = 0.04) -> View:
    d, right, up = _basis(direction)
    V = np.asarray(mesh.vertices, float)
    F = np.asarray(mesh.faces, np.int64)
    center = (V.min(0) + V.max(0)) / 2
    rel = V - center
    px = rel @ right
    py = rel @ up
    ext = max(np.ptp(px), np.ptp(py), 1e-9)
    scale = size * (1 - 2 * margin) / ext
    sx = px * scale + size / 2
    sy = -py * scale + size / 2
    depth = rel @ d  # maior = mais longe da câmera

    normals = np.asarray(mesh.face_normals, float)
    facing = normals @ d < 0
    fid = np.nonzero(facing)[0]
    face_id = _raster(sx, sy, depth, F[fid], fid, size)

    # sombreado: luz vinda da câmera + um pouco de cima, para as dobras aparecerem
    light = -d + 0.5 * up
    light /= np.linalg.norm(light)
    shade = np.clip(normals @ light, 0, 1)
    shade = 0.18 + 0.82 * shade ** 1.3
    img = np.full((size, size), 255.0)  # fundo branco
    m = face_id >= 0
    img[m] = 30 + 200 * shade[face_id[m]]
    img = _outline(img, face_id, depth, F, scale)
    if AO:
        img = _cavities(img, face_id, depth, F, scale)
    rgb = np.repeat(img[:, :, None], 3, axis=2).clip(0, 255).astype(np.uint8)
    return View(d, right, up, center, scale, size, rgb, face_id)


AO = True


def _cavities(img, face_id, depth_v, F, scale):
    """Escurece os vãos (onde a superfície fica mais funda que a vizinhança): a barra do jaleco
    sobre a calça, a manga sobre a mão. Ajuda a IA a ver onde uma peça de roupa termina."""
    from scipy.ndimage import gaussian_filter
    m = face_id >= 0
    z = np.zeros(face_id.shape)
    z[m] = depth_v[F[face_id[m]]].mean(axis=1) * scale
    w = gaussian_filter(m.astype(float), 6)
    zb = gaussian_filter(z, 6) / np.maximum(w, 1e-6)
    occ = np.clip((z - zb) / 6.0, 0, 1)
    out = img.copy()
    out[m] *= 1 - 0.65 * occ[m]
    return out


def _outline(img, face_id, depth_v, F, scale):
    """Escurece onde a profundidade salta (silhueta e partes na frente de outras)."""
    m = face_id >= 0
    zf = np.full(face_id.shape, 1e9)
    zf[m] = depth_v[F[face_id[m]]].mean(axis=1) * scale  # profundidade em pixels
    lim = 0.025 * face_id.shape[0]
    edge = np.zeros_like(m)
    for dy, dx in ((0, 1), (1, 0)):
        a = zf[: zf.shape[0] - dy, : zf.shape[1] - dx]
        b = zf[dy:, dx:]
        jump = np.abs(a - b) > lim
        edge[: zf.shape[0] - dy, : zf.shape[1] - dx] |= jump
        edge[dy:, dx:] |= jump
    out = img.copy()
    out[edge & m] *= 0.45
    return out


def _raster(sx, sy, depth, F, fid, size):
    """z-buffer vetorizado: cada triângulo testa os pixels da sua caixa."""
    if len(F) == 0:
        return np.full((size, size), -1, np.int64)
    x0, x1, x2 = sx[F[:, 0]], sx[F[:, 1]], sx[F[:, 2]]
    y0, y1, y2 = sy[F[:, 0]], sy[F[:, 1]], sy[F[:, 2]]
    z = (depth[F[:, 0]] + depth[F[:, 1]] + depth[F[:, 2]]) / 3
    xmin = np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(np.int64)
    xmax = np.ceil(np.maximum(np.maximum(x0, x1), x2)).astype(np.int64)
    ymin = np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(np.int64)
    ymax = np.ceil(np.maximum(np.maximum(y0, y1), y2)).astype(np.int64)
    w = np.maximum(xmax - xmin, ymax - ymin) + 1
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    ok = np.abs(area) > 1e-12
    # profundidade quantizada na chave (prof << 32 | índice): o menor vence
    zq = ((z - z.min()) / max(np.ptp(z), 1e-12) * (2 ** 30)).astype(np.int64)
    best = np.full(size * size, np.iinfo(np.int64).max, np.int64)
    idx_all = np.arange(len(F), dtype=np.int64)

    def emit(sel, px, py):
        inside = (px >= 0) & (px < size) & (py >= 0) & (py < size)
        cx = px + 0.5
        cy = py + 0.5
        a0 = (x1[sel] - cx) * (y2[sel] - cy) - (x2[sel] - cx) * (y1[sel] - cy)
        a1 = (x2[sel] - cx) * (y0[sel] - cy) - (x0[sel] - cx) * (y2[sel] - cy)
        a2 = (x0[sel] - cx) * (y1[sel] - cy) - (x1[sel] - cx) * (y0[sel] - cy)
        s = np.sign(area[sel])
        eps = -1e-9
        hit = inside & (a0 * s >= eps) & (a1 * s >= eps) & (a2 * s >= eps)
        if not hit.any():
            return
        key = (zq[sel][hit] << 32) | idx_all[sel][hit]
        np.minimum.at(best, py[hit] * size + px[hit], key)

    # triângulos pequenos (quase todos): todos de uma vez, deslocamento por deslocamento
    small_lim = 6
    small = ok & (w <= small_lim)
    sel = np.nonzero(small)[0]
    tiny = np.abs(area[sel]) < 1.0  # menos de meio pixel: só o centro conta (malhas muito densas)
    allsmall, sel = sel, sel[~tiny]
    for oy in range(small_lim):
        for ox in range(small_lim):
            s2 = sel[(xmin[sel] + ox <= xmax[sel]) & (ymin[sel] + oy <= ymax[sel])]
            if len(s2):
                emit(s2, xmin[s2] + ox, ymin[s2] + oy)
    # o centro de cada triângulo pequeno sempre marca (triângulos menores que um pixel)
    sel = allsmall
    if len(sel):
        cxp = np.clip(((x0 + x1 + x2) / 3)[sel].astype(np.int64), 0, size - 1)
        cyp = np.clip(((y0 + y1 + y2) / 3)[sel].astype(np.int64), 0, size - 1)
        np.minimum.at(best, cyp * size + cxp, (zq[sel] << 32) | sel)
    # triângulos grandes: todos os pixels das caixas de uma vez (em blocos)
    big = np.nonzero(ok & (w > small_lim))[0]
    if len(big):
        bx0 = np.clip(xmin[big], 0, size - 1)
        by0 = np.clip(ymin[big], 0, size - 1)
        bw = np.clip(xmax[big], 0, size - 1) - bx0 + 1
        bh = np.clip(ymax[big], 0, size - 1) - by0 + 1
        cnt = bw * bh
        start = 0
        while start < len(big):
            cum = np.cumsum(cnt[start:])
            stop = start + max(1, int(np.searchsorted(cum, 8_000_000)))
            rng = slice(start, stop)
            c = cnt[rng]
            rep = np.repeat(np.arange(stop - start), c)
            local = np.arange(int(c.sum())) - np.repeat(np.cumsum(c) - c, c)
            px = bx0[rng][rep] + local % bw[rng][rep]
            py = by0[rng][rep] + local // bw[rng][rep]
            emit(big[rng][rep], px, py)
            start = stop
    out = np.full(size * size, -1, np.int64)
    hit = best != np.iinfo(np.int64).max
    out[hit] = fid[best[hit] & 0xFFFFFFFF]
    return _fill_pinholes(out.reshape(size, size)).astype(np.int32)


def _fill_pinholes(fid):
    """Pixel vazio cercado de modelo (furinho entre triângulos minúsculos) recebe o vizinho."""
    for _ in range(2):
        hole = fid < 0
        inner = hole[1:-1, 1:-1]
        nb = [fid[1:-1, :-2], fid[1:-1, 2:], fid[:-2, 1:-1], fid[2:, 1:-1]]
        full = sum((x >= 0).astype(np.int8) for x in nb)
        take = inner & (full >= 3)
        if not take.any():
            break
        pick = np.where(nb[0] >= 0, nb[0], np.where(nb[1] >= 0, nb[1], np.where(nb[2] >= 0, nb[2], nb[3])))
        sub = fid[1:-1, 1:-1]
        sub[take] = pick[take]
    return fid


def render_views(mesh: trimesh.Trimesh, size: int = 1024, n_around: int = 8) -> list[View]:
    return [render(mesh, d, size) for d in view_directions(n_around)]
