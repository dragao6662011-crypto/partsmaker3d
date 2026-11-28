"""Sistema de unidades.

Internamente o PartsMaker 3D trabalha SEMPRE em milímetros, que é a unidade
usada pelos fatiadores (Bambu Studio, PrusaSlicer, Cura). A unidade de
exibição é apenas uma preferência visual e não altera a geometria.
"""
from __future__ import annotations

from enum import Enum


class Unit(str, Enum):
    MM = "mm"
    CM = "cm"
    M = "m"

    @property
    def to_mm(self) -> float:
        """Quantos milímetros cabem em 1 unidade."""
        return {Unit.MM: 1.0, Unit.CM: 10.0, Unit.M: 1000.0}[self]

    @property
    def label(self) -> str:
        return {Unit.MM: "Milímetros (mm)", Unit.CM: "Centímetros (cm)", Unit.M: "Metros (m)"}[self]

    @classmethod
    def parse(cls, value: str | "Unit") -> "Unit":
        if isinstance(value, Unit):
            return value
        return cls(str(value).strip().lower())


DEFAULT_UNIT = Unit.MM


def mm_to(value_mm: float, unit: Unit) -> float:
    return value_mm / unit.to_mm


def format_length(value_mm: float, unit: Unit, decimals: int | None = None) -> str:
    """Formata um comprimento em mm na unidade pedida, com vírgula decimal (pt-BR)."""
    v = mm_to(value_mm, unit)
    if decimals is None:
        decimals = {Unit.MM: 2, Unit.CM: 3, Unit.M: 4}[unit]
    text = f"{v:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{text} {unit.value}"


def format_dims(extents_mm, unit: Unit) -> str:
    return " × ".join(format_length(float(e), unit) for e in extents_mm)


def format_dims_compact(extents_mm, unit: Unit) -> str:
    """'59,85 × 44,15 × 100,00 mm' (uma unidade só no final)."""
    vals = [format_length(float(e), unit).rsplit(" ", 1)[0] for e in extents_mm]
    return " × ".join(vals) + f" {unit.value}"
