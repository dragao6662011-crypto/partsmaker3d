"""Perfis de tolerância (folgas) por material e impressora.

Os valores de fábrica são pontos de partida. Cada impressora é diferente:
imprima a peça de calibração (menu Encaixes) e salve o seu próprio perfil.

Folga radial = folga POR LADO aplicada à cavidade (o furo fica com o diâmetro do
pino + 2 × folga). Folga de profundidade = espaço extra no fundo da cavidade.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass

FIT_SLIDE = "deslizante"
FIT_PRESS = "pressão"


@dataclass
class ToleranceProfile:
    name: str
    material: str
    slide_clearance: float  # mm por lado, ajuste deslizante (monta e desmonta)
    press_clearance: float  # mm por lado, ajuste de pressão (fica preso)
    depth_clearance: float  # mm no fundo da cavidade
    min_wall: float = 1.2  # espessura mínima que deve sobrar em volta da cavidade
    flexible: bool = False  # material flexível (TPU): sem ajuste de pressão automático
    builtin: bool = False

    def clearance(self, fit: str) -> float:
        return self.press_clearance if fit == FIT_PRESS else self.slide_clearance


BUILTIN = [
    ToleranceProfile("PLA", "PLA", 0.15, 0.05, 0.30, 1.2, builtin=True),
    ToleranceProfile("PETG", "PETG", 0.20, 0.08, 0.35, 1.2, builtin=True),
    ToleranceProfile("ABS/ASA", "ABS/ASA", 0.20, 0.08, 0.35, 1.4, builtin=True),
    ToleranceProfile("TPU", "TPU", 0.25, 0.10, 0.40, 1.6, flexible=True, builtin=True),
    ToleranceProfile("Resina", "Resina", 0.08, 0.03, 0.15, 1.0, builtin=True),
]


def config_dir() -> str:
    override = os.environ.get("PARTSMAKER3D_CONFIG")
    if override:
        os.makedirs(override, exist_ok=True)
        return override
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.path.expanduser("~/.config")
    path = os.path.join(base or os.path.expanduser("~"), "PartsMaker3D")
    os.makedirs(path, exist_ok=True)
    return path


def profiles_path() -> str:
    return os.path.join(config_dir(), "perfis_tolerancia.json")


def load_profiles(path: str | None = None) -> list[ToleranceProfile]:
    """Perfis de fábrica + perfis do usuário (um perfil do usuário com o mesmo nome substitui o de fábrica)."""
    profiles = {p.name: p for p in BUILTIN}
    path = path or profiles_path()
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                for item in json.load(fh):
                    item.pop("builtin", None)
                    p = ToleranceProfile(**item)
                    profiles[p.name] = p
        except (OSError, ValueError, TypeError):
            pass
    return list(profiles.values())


def save_user_profiles(profiles: list[ToleranceProfile], path: str | None = None) -> str:
    path = path or profiles_path()
    builtin = {p.name: p for p in BUILTIN}
    custom = [asdict(p) for p in profiles if not (p.builtin and asdict(p) == asdict(builtin.get(p.name, p)))]
    for c in custom:
        c.pop("builtin", None)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(custom, fh, ensure_ascii=False, indent=2)
    return path


def get_profile(name: str, profiles=None) -> ToleranceProfile:
    for p in profiles or load_profiles():
        if p.name == name:
            return p
    return BUILTIN[0]
