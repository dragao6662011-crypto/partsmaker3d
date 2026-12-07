"""Peça de calibração de tolerância.

Gera uma placa com 8 furos de Ø6 mm com folgas de 0,05 a 0,40 mm por lado e uma
barra com pinos de Ø6 mm. Imprima as duas peças com a sua impressora e material,
encaixe os pinos e escolha o furo com o ajuste desejado:
* o primeiro furo em que o pino entra e sai com a mão = ajuste deslizante;
* o furo anterior (entra só apertado) = ajuste de pressão.
Abaixo de cada furo há pontinhos: 1 ponto = 0,05 mm, 2 pontos = 0,10 mm, ... 8 = 0,40 mm.
"""
from __future__ import annotations

import manifold3d as mf
import trimesh

from .shapes import to_trimesh

CLEARANCES = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40]
PIN_D = 6.0
DEPTH = 6.0
PITCH = 11.0


def calibration_plate() -> trimesh.Trimesh:
    n = len(CLEARANCES)
    w, l, t = PITCH * n + 4, 22.0, DEPTH + 2.0
    plate = mf.Manifold.cube((w, l, t)).translate((-2, -4, 0))
    for i, c in enumerate(CLEARANCES):
        x = i * PITCH + PITCH / 2 - 2
        hole = mf.Manifold.cylinder(DEPTH + 1, PIN_D / 2 + c, PIN_D / 2 + c, 64).translate((x, 8, t - DEPTH))
        plate = plate - hole
        for k in range(i + 1):  # pontinhos indicando a folga
            row, col = divmod(k, 4)
            dot = mf.Manifold.cylinder(1.0, 0.6, 0.6, 16).translate((x - 3.3 + col * 2.2, -0.5 - row * 2.0, t - 0.6))
            plate = plate - dot
    return to_trimesh(plate)


def calibration_pins() -> trimesh.Trimesh:
    n = len(CLEARANCES)
    bar = mf.Manifold.cube((PITCH * n + 4, 8.0, 3.0)).translate((-2, -4, 0))
    for i in range(n):
        x = i * PITCH + PITCH / 2 - 2
        pin = mf.Manifold.cylinder(DEPTH - 0.5, PIN_D / 2, PIN_D / 2, 64).translate((x, 0, 3.0))
        tip = mf.Manifold.cylinder(0.5, PIN_D / 2, PIN_D / 2 - 0.5, 64).translate((x, 0, 3.0 + DEPTH - 0.5))
        bar = bar + pin + tip
    return to_trimesh(bar)
