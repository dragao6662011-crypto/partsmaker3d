"""Fontes do sistema e contorno das letras.

As letras são lidas direto do arquivo da fonte (TTF/OTF/TTC) com o fontTools e
viram polígonos 2D em milímetros. Curvas são divididas em pequenos segmentos.
Acentos (ã, é, ç...) são glifos compostos: o fontTools os decompõe sozinho.
"""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

log = logging.getLogger(__name__)

FONT_EXTS = (".ttf", ".otf", ".ttc")
CURVE_STEPS = 8  # segmentos por curva (suficiente para letras de 3 mm a 50 mm)

# Fontes grossas primeiro: imprimem melhor em relevo.
PREFERRED = (
    "Arial Black", "Arial Bold", "Segoe UI Black", "Segoe UI Bold", "Verdana Bold", "Arial",
    "DejaVu Sans Bold", "Liberation Sans Bold", "Helvetica Bold", "DejaVu Sans",
)


class FontError(Exception):
    pass


def font_dirs() -> list[str]:
    dirs = []
    if os.name == "nt":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(os.path.join(windir, "Fonts"))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(os.path.join(local, "Microsoft", "Windows", "Fonts"))
    elif sys.platform == "darwin":
        dirs += ["/System/Library/Fonts", "/Library/Fonts", os.path.expanduser("~/Library/Fonts")]
    else:
        dirs += ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
                 os.path.expanduser("~/.local/share/fonts")]
    bundled = os.path.join(os.path.dirname(__file__), "..", "..", "assets", "fonts")
    dirs.append(os.path.normpath(bundled))
    return [d for d in dirs if os.path.isdir(d)]


def _font_name(path: str) -> str | None:
    from fontTools.ttLib import TTFont

    try:
        f = TTFont(path, lazy=True, fontNumber=0)
        name = f["name"]
        family = name.getDebugName(16) or name.getDebugName(1)
        style = name.getDebugName(17) or name.getDebugName(2) or ""
        if "glyf" not in f and "CFF " not in f:
            return None
        f.close()
    except Exception:  # noqa: BLE001 - fonte corrompida ou formato não suportado
        return None
    if not family:
        return None
    style = style.strip()
    return family.strip() if style.lower() in ("", "regular", "normal", "book") else f"{family.strip()} {style}"


@lru_cache(maxsize=1)
def system_fonts() -> dict[str, str]:
    """Nome visível -> caminho do arquivo, em ordem alfabética."""
    found: dict[str, str] = {}
    for d in font_dirs():
        for root, _dirs, files in os.walk(d):
            for fn in files:
                if fn.lower().endswith(FONT_EXTS):
                    path = os.path.join(root, fn)
                    name = _font_name(path)
                    if name and name not in found:
                        found[name] = path
    return dict(sorted(found.items(), key=lambda kv: kv[0].lower()))


def default_font() -> str | None:
    fonts = system_fonts()
    for name in PREFERRED:
        if name in fonts:
            return name
    return next(iter(fonts), None)


def resolve_font(name_or_path: str | None) -> str:
    """Aceita o nome mostrado na lista ou um caminho de arquivo."""
    if name_or_path and os.path.isfile(name_or_path):
        return name_or_path
    fonts = system_fonts()
    if name_or_path in fonts:
        return fonts[name_or_path]
    fallback = default_font()
    if fallback is None:
        raise FontError("Nenhuma fonte foi encontrada no computador.")
    if name_or_path:
        log.warning("Fonte %r não encontrada; usando %s", name_or_path, fallback)
    return fonts[fallback]


@dataclass
class _LoadedFont:
    font: object
    glyphs: object
    cmap: dict
    cap_height: float  # em unidades da fonte
    advances: dict


@lru_cache(maxsize=16)
def _load(path: str) -> _LoadedFont:
    from fontTools.ttLib import TTFont

    try:
        f = TTFont(path, fontNumber=0)
    except Exception as exc:  # noqa: BLE001
        raise FontError(f"Não foi possível ler a fonte {os.path.basename(path)}: {exc}") from exc
    upm = f["head"].unitsPerEm
    cap = 0
    os2 = f.get("OS/2")
    if os2 is not None and getattr(os2, "sCapHeight", 0):
        cap = os2.sCapHeight
    gs = f.getGlyphSet()
    cmap = f.getBestCmap() or {}
    if not cap and ord("H") in cmap:  # mede a altura do H
        from fontTools.pens.boundsPen import BoundsPen
        bp = BoundsPen(gs)
        gs[cmap[ord("H")]].draw(bp)
        if bp.bounds:
            cap = bp.bounds[3]
    if not cap:
        cap = 0.7 * upm
    return _LoadedFont(f, gs, cmap, float(cap), {k: v[0] for k, v in f["hmtx"].metrics.items()})


def _polyline_pen(glyphset):
    from fontTools.pens.basePen import BasePen

    class PolyPen(BasePen):
        def __init__(self):
            super().__init__(glyphset)
            self.contours: list[list[tuple[float, float]]] = []
            self._cur: list[tuple[float, float]] = []

        def _moveTo(self, pt):
            self._cur = [pt]

        def _lineTo(self, pt):
            self._cur.append(pt)

        def _qCurveToOne(self, p1, p2):
            p0 = np.asarray(self._getCurrentPoint(), float)
            p1, p2 = np.asarray(p1, float), np.asarray(p2, float)
            for t in np.linspace(0, 1, CURVE_STEPS + 1)[1:]:
                self._cur.append(tuple((1 - t) ** 2 * p0 + 2 * (1 - t) * t * p1 + t * t * p2))

        def _curveToOne(self, p1, p2, p3):
            p0 = np.asarray(self._getCurrentPoint(), float)
            p1, p2, p3 = (np.asarray(p, float) for p in (p1, p2, p3))
            for t in np.linspace(0, 1, CURVE_STEPS + 1)[1:]:
                s = 1 - t
                self._cur.append(tuple(s ** 3 * p0 + 3 * s * s * t * p1 + 3 * s * t * t * p2 + t ** 3 * p3))

        def _closePath(self):
            if len(self._cur) >= 3:
                self.contours.append(self._cur)
            self._cur = []

        _endPath = _closePath

    return PolyPen()


@dataclass
class TextOutline:
    contours: list[np.ndarray]  # polígonos em mm (regra de preenchimento: não-zero)
    width: float
    height: float
    missing: list[str]


def text_outline(text: str, font: str | None, size_mm: float, spacing_mm: float = 0.0,
                 align: str = "centro", line_spacing: float = 1.4) -> TextOutline:
    """Contornos do texto centralizados em (0, 0).

    ``size_mm`` é a altura das letras maiúsculas. Textos com várias linhas são
    alinhados à esquerda, ao centro ou à direita.
    """
    lf = _load(resolve_font(font))
    scale = size_mm / lf.cap_height
    lines = text.split("\n")
    missing: list[str] = []
    line_items = []
    for li, line in enumerate(lines):
        x = 0.0
        contours = []
        for ch in line:
            gname = lf.cmap.get(ord(ch))
            if gname is None:
                if not ch.isspace() and ch not in missing:
                    missing.append(ch)
                gname = lf.cmap.get(ord(" "))
                x += (lf.advances.get(gname, lf.cap_height * 0.4) if gname else lf.cap_height * 0.4) * scale
                x += spacing_mm
                continue
            pen = _polyline_pen(lf.glyphs)
            lf.glyphs[gname].draw(pen)
            for c in pen.contours:
                a = np.asarray(c, float) * scale
                a[:, 0] += x
                contours.append(a)
            x += lf.advances.get(gname, 0) * scale + spacing_mm
        width = max(x - spacing_mm, 0.0) if line else 0.0
        line_items.append((contours, width))
    block_w = max((w for _, w in line_items), default=0.0)
    pitch = size_mm * line_spacing
    block_h = size_mm + pitch * (len(lines) - 1)
    out = []
    for li, (contours, w) in enumerate(line_items):
        if align == "esquerda":
            dx = -block_w / 2
        elif align == "direita":
            dx = block_w / 2 - w
        else:
            dx = -w / 2
        dy = block_h / 2 - size_mm - li * pitch
        for c in contours:
            out.append(c + (dx, dy))
    return TextOutline(out, block_w, block_h, missing)
