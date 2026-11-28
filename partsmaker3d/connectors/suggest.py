"""FASE 2: sugestão automática do tipo, tamanho e posição dos encaixes.

Regras (adaptação à geometria):
* o encaixe + folga + parede mínima precisa caber dentro da superfície de contato
  (longe das bordas, então não atravessa a superfície externa);
* a cavidade + parede mínima precisa caber em profundidade dentro da peça;
* o tamanho é reduzido até caber; se nem o mínimo couber, nenhuma solução é
  proposta e o usuário é avisado (nunca sacrificar a peça);
* contato arredondado deixa a peça girar: sugere-se antirrotação (chave ou 2 pinos);
* contato alongado: pino retangular ou dois pinos ao longo do eixo maior;
* várias regiões (ex.: as duas pernas num corte só): um encaixe por região;
* material flexível ou parede fina: nada de ajuste de pressão automático.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .contact import ContactAnalysis, Region, depth_available, fits_in_region
from .shapes import Connector, JointConfig, footprint_section
from .tolerance import FIT_PRESS, FIT_SLIDE, ToleranceProfile

MIN_DIAMETER = 2.0
MAX_DIAMETER = 12.0
MIN_HEIGHT = 2.0
MAGNETS = [(8.0, 3.0), (6.0, 3.0), (5.0, 2.0), (4.0, 2.0), (3.0, 1.0)]


@dataclass
class Suggestion:
    title: str
    reason: str
    config: JointConfig
    recommended: bool = False
    tags: list[str] = field(default_factory=list)


def _r05(x: float) -> float:
    return math.floor(x * 2) / 2


def _depth_limit(analysis: ContactAnalysis, c: Connector, cfg: JointConfig, into_a: bool) -> float:
    """Altura máxima do pino (descontando folga de fundo) na peça da cavidade."""
    fp = footprint_section(c, cfg.clearance)
    local = analysis.local_a if into_a else analysis.local_b
    side = 1 if into_a else -1
    d = depth_available(local, fp, side, cfg.min_wall)
    return d - cfg.depth_clearance


def _fits(region: Region, c: Connector, cfg: JointConfig) -> bool:
    return fits_in_region(region, footprint_section(c, cfg.clearance + cfg.min_wall))


def _size_round(region: Region, cfg: JointConfig, kind: str, analysis: ContactAnalysis,
                center=None, max_d=None) -> Connector | None:
    """Maior pino redondo (até um alvo proporcional à região) que cabe em área e profundidade."""
    cu, cv = center or region.center
    r_allow = region.inscribed_radius - cfg.clearance - cfg.min_wall
    target = min(0.45 * region.minor, MAX_DIAMETER, 2 * r_allow, max_d or MAX_DIAMETER)
    d = _r05(target)
    into_a = cfg.pin_on == "b"
    while d >= MIN_DIAMETER:
        c = Connector(kind=kind, u=cu, v=cv, diameter=d, height=1.5 * d)
        if _fits(region, c, cfg):
            h = min(1.5 * d, _depth_limit(analysis, c, cfg, into_a), 20.0)
            if h >= MIN_HEIGHT:
                c.height = round(h, 1)
                return c
        d -= 0.5
    return None


def _two_pins(region: Region, cfg: JointConfig, analysis: ContactAnalysis) -> list[Connector] | None:
    a = math.radians(region.major_angle)
    axis = np.array([math.cos(a), math.sin(a)])
    base = np.array(region.centroid)
    d = _r05(min(0.3 * region.minor, 0.25 * region.major, MAX_DIAMETER))
    into_a = cfg.pin_on == "b"
    while d >= MIN_DIAMETER:
        for t in np.linspace(region.major / 2, d / 2 + cfg.min_wall, 24):
            if 2 * t < d + 2 * cfg.clearance + cfg.min_wall:
                break
            pins = [Connector("cilindrico", *(base + s * t * axis), diameter=d, height=1.5 * d) for s in (1, -1)]
            if all(_fits(region, c, cfg) for c in pins):
                hs = [min(1.5 * d, _depth_limit(analysis, c, cfg, into_a), 20.0) for c in pins]
                if min(hs) >= MIN_HEIGHT:
                    for c in pins:
                        c.height = round(min(hs), 1)
                    return pins
        d -= 0.5
    return None


def _rect(region: Region, cfg: JointConfig, analysis: ContactAnalysis) -> Connector | None:
    w = _r05(min(0.35 * region.minor, 10.0))
    into_a = cfg.pin_on == "b"
    while w >= MIN_DIAMETER:
        length = _r05(min(2.2 * w, 0.6 * region.major))
        while length >= w:
            c = Connector("retangular", *region.center, width=w, length=length, height=1.5 * w,
                          rotation=region.major_angle - 90.0)
            if _fits(region, c, cfg):
                h = min(1.5 * w, _depth_limit(analysis, c, cfg, into_a), 20.0)
                if h >= MIN_HEIGHT:
                    c.height = round(h, 1)
                    return c
            length -= 1.0
        w -= 0.5
    return None


def _magnet(region: Region, cfg: JointConfig, analysis: ContactAnalysis) -> Connector | None:
    for dia, thick in MAGNETS:
        c = Connector("ima", *region.center, diameter=dia, height=thick)
        if not _fits(region, c, cfg):
            continue
        fp = footprint_section(c, cfg.clearance)
        need = thick + cfg.depth_clearance
        if (depth_available(analysis.local_a, fp, 1, cfg.min_wall) >= need
                and depth_available(analysis.local_b, fp, -1, cfg.min_wall) >= need):
            return c
    return None


def base_config(profile: ToleranceProfile, fit: str = FIT_SLIDE, pin_on: str = "b") -> JointConfig:
    if profile.flexible and fit == FIT_PRESS:
        fit = FIT_SLIDE
    return JointConfig(connectors=[], pin_on=pin_on, profile=profile.name, fit=fit,
                       clearance=profile.clearance(fit), depth_clearance=profile.depth_clearance,
                       min_wall=profile.min_wall)


def suggest(analysis: ContactAnalysis, base: JointConfig) -> tuple[list[Suggestion], str | None]:
    """Lista de alternativas (a primeira é a recomendada) ou mensagem explicando por que não há."""
    def cfg_with(conns):
        c = JointConfig(**{**base.__dict__, "connectors": conns})
        return c

    regions = analysis.regions
    if not regions:
        return [], "As peças não têm superfície de contato em comum neste corte."
    out: list[Suggestion] = []

    if len(regions) > 1:
        pins = [_size_round(r, base, "cilindrico", analysis) for r in regions]
        if all(pins):
            out.append(Suggestion(
                f"Um pino por região ({len(regions)} pinos)",
                f"O corte passa por {len(regions)} regiões separadas; cada uma recebe seu pino, "
                "o que também impede o giro.", cfg_with(pins), tags=["multi"]))
        mags = [_magnet(r, base, analysis) for r in regions]
        if all(mags):
            out.append(Suggestion("Ímãs em cada região", "Montagem sem cola e desmontável.",
                                  cfg_with(mags), tags=["ima"]))
        if out:
            out[0].recommended = True
            return out, None
        # pedacinhos de contato (ex.: onde uma aba encosta) não impedem o encaixe na região
        # principal: usa só as regiões onde cabe pino, se elas forem a maior parte do contato
        fits = [r for r, p in zip(regions, pins) if p]
        total = sum(r.area for r in regions)
        if fits and sum(r.area for r in fits) >= 0.7 * total:
            import dataclasses
            sub, msg = suggest(dataclasses.replace(analysis, regions=fits), base)
            if sub:
                return sub, msg
        return [], ("Não foi encontrada uma solução segura: alguma região é pequena demais para um "
                    "encaixe com a parede mínima configurada.")

    region = regions[0]
    single = _size_round(region, base, "cilindrico", analysis)
    if single is None:
        mag = _magnet(region, base, analysis)
        if mag:
            return [Suggestion("Ímã", "Não cabe pino com segurança, mas cabe um ímã pequeno.",
                               cfg_with([mag]), recommended=True, tags=["ima"])], None
        return [], (
            f"Não há espaço seguro para um encaixe: a superfície de contato tem só "
            f"{region.area:.0f} mm² e o maior círculo que cabe tem Ø{2 * region.inscribed_radius:.1f} mm. "
            f"Com folga e parede mínima de {base.min_wall:.1f} mm, qualquer pino atravessaria a peça. "
            "Experimente cortar numa região mais larga ou reduzir a parede mínima."
        )

    round_shape = region.aspect < 1.6
    key = _size_round(region, base, "chave", analysis)
    two = _two_pins(region, base, analysis)
    rect = _rect(region, base, analysis) if not round_shape else None
    cone = _size_round(region, base, "conico", analysis)
    mag = _magnet(region, base, analysis)

    dims = f"Ø{single.diameter:g} × {single.height:g} mm"
    if round_shape:
        if key:
            out.append(Suggestion(f"Pino com chave antirrotação Ø{key.diameter:g} × {key.height:g} mm",
                                  "A superfície de contato é arredondada, então a peça giraria num pino "
                                  "comum. O lado chato do pino trava o giro. Ideal para cabeças.",
                                  cfg_with([key]), tags=["antirrotacao"]))
        if two:
            out.append(Suggestion(f"Dois pinos Ø{two[0].diameter:g} mm",
                                  "Dois pinos também impedem o giro e distribuem o esforço.",
                                  cfg_with(two), tags=["antirrotacao"]))
        out.append(Suggestion(f"Pino cilíndrico {dims}",
                              "O mais simples de imprimir. Deixa a peça girar, o que é bom para "
                              "posar braços e cabeças.", cfg_with([single])))
    else:
        if rect:
            out.append(Suggestion(f"Pino retangular {rect.width:g} × {rect.length:g} mm",
                                  "A superfície é alongada; um pino retangular aproveita o espaço e não gira.",
                                  cfg_with([rect]), tags=["antirrotacao"]))
        if two:
            out.append(Suggestion(f"Dois pinos Ø{two[0].diameter:g} mm",
                                  "Distribuídos ao longo da superfície alongada; impedem o giro.",
                                  cfg_with(two), tags=["antirrotacao"]))
        out.append(Suggestion(f"Pino cilíndrico {dims}", "O mais simples de imprimir; permite girar.",
                              cfg_with([single])))
    if cone:
        out.append(Suggestion(f"Pino cônico Ø{cone.diameter:g} × {cone.height:g} mm",
                              "Ponta mais fina: encaixa e centraliza com facilidade.", cfg_with([cone])))
    if mag:
        out.append(Suggestion(f"Ímãs Ø{mag.diameter:g} × {mag.height:g} mm",
                              "Um bolsão em cada peça para ímãs de neodímio: monta sem cola e desmonta.",
                              cfg_with([mag]), tags=["ima"]))
    out[0].recommended = True
    return out, None
