"""Transformações que preservam a proporção do objeto.

Nenhuma destas funções é chamada automaticamente: só por ação explícita do
usuário, e sempre registrada no histórico.
"""
from __future__ import annotations

import numpy as np
import trimesh

from .units import Unit


def scaled(mesh: trimesh.Trimesh, factor: float, about=None) -> trimesh.Trimesh:
    """Escala uniforme (mesma proporção nos três eixos)."""
    if not np.isfinite(factor) or factor <= 0:
        raise ValueError("O fator de escala precisa ser positivo.")
    out = mesh.copy()
    m = np.eye(4) * factor
    m[3, 3] = 1.0
    if about is not None:
        about = np.asarray(about, dtype=float)
        t = np.eye(4)
        t[:3, 3] = about - about * factor
        m = t @ m
    out.apply_transform(m)
    return out


def unit_factor(file_unit: Unit) -> float:
    """Fator para converter valores do arquivo para milímetros."""
    return file_unit.to_mm


def height_factor(current_height: float, target_height_mm: float) -> float:
    if current_height <= 0:
        raise ValueError("O modelo não tem altura mensurável.")
    return target_height_mm / current_height


# Gira +90° em X: o que era Y (para cima no glTF) vira Z (para cima no fatiador).
Y_UP_TO_Z_UP = trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])


def rotated(mesh: trimesh.Trimesh, matrix) -> trimesh.Trimesh:
    out = mesh.copy()
    out.apply_transform(matrix)
    return out


def rotation_about_axis(axis: str, degrees: float) -> np.ndarray:
    vec = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1]}[axis.lower()]
    return trimesh.transformations.rotation_matrix(np.radians(degrees), vec)


def drop_to_floor_matrix(bounds) -> np.ndarray:
    """Translação que apoia o conjunto em Z=0 e centraliza em X/Y."""
    lo, hi = np.asarray(bounds)
    center = (lo + hi) / 2
    m = np.eye(4)
    m[:3, 3] = [-center[0], -center[1], -lo[2]]
    return m
