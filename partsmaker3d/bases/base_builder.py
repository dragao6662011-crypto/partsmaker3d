"""Bases e totens com textos em relevo ou gravados.

Como a peça é construída (tudo com Manifold3D, sempre fechado):

1. ``footprint`` desenha o contorno 2D da base (retângulo com cantos
   arredondados, círculo, oval, polígono regular).
2. ``body`` empilha três contornos: o de baixo, o do início do chanfro
   (menor, conforme a inclinação das laterais) e o do topo (menor ainda,
   conforme o chanfro). O sólido é o fecho convexo desses contornos, então
   inclinação e chanfro saem com faces retas e exatas. O totem é inclinado
   para trás com um cisalhamento: a sola continua plana na mesa.
3. Cada texto vira contorno 2D (``fonts.text_outline``), é extrudado ao longo
   da normal da face escolhida e somado (relevo) ou subtraído (gravado).
4. ``check_*`` avisa o que pode falhar na impressão: traços finos, texto fora
   da face, gravação mais funda que a peça.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, fields

import numpy as np
import trimesh

try:
    import manifold3d as mf
except ImportError:  # pragma: no cover
    mf = None

from .fonts import FontError, text_outline

SHAPES = {
    "retangular": "Retangular",
    "redonda": "Redonda",
    "oval": "Oval",
    "poligono": "Polígono (hexágono, octógono…)",
    "totem": "Totem (placa em pé)",
}
FACES = {
    "topo": ("Topo", (0.0, 0.0, 1.0)),
    "frente": ("Frente", (0.0, -1.0, 0.0)),
    "tras": ("Trás", (0.0, 1.0, 0.0)),
    "esquerda": ("Esquerda", (-1.0, 0.0, 0.0)),
    "direita": ("Direita", (1.0, 0.0, 0.0)),
}
FLAT_SIDE_SHAPES = ("retangular", "poligono", "totem")  # formas com laterais retas
MODES = {"relevo": "Relevo (saliente)", "gravado": "Gravado (negativo)"}
ALIGNS = {"centro": "Centro", "esquerda": "Esquerda", "direita": "Direita"}

MIN_FEATURE_MM = 0.8  # traço mínimo que um bico de 0,4 mm imprime com segurança
CIRCLE_SEGMENTS = 128
EMBED_MM = 0.3  # o relevo entra um pouco na base para a união ficar sólida


class BaseError(Exception):
    """Erro com mensagem pronta para o usuário."""


@dataclass
class TextSpec:
    text: str = "TEXTO"
    font: str | None = None  # nome da fonte (lista do sistema) ou caminho
    size: float = 8.0  # altura das maiúsculas, mm
    mode: str = "relevo"
    depth: float = 1.0  # altura do relevo ou profundidade da gravação, mm
    face: str = "topo"
    offset_u: float = 0.0  # deslocamento na face (horizontal), mm
    offset_v: float = 0.0  # deslocamento na face (vertical), mm
    rotation: float = 0.0  # graus, no plano da face
    spacing: float = 0.0  # espaço extra entre letras, mm
    align: str = "centro"

    @classmethod
    def from_dict(cls, d: dict) -> "TextSpec":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class BaseSpec:
    shape: str = "retangular"
    width: float = 60.0  # X, mm (diâmetro na redonda)
    depth: float = 40.0  # Y, mm (espessura no totem)
    height: float = 8.0  # Z, mm
    sides: int = 6  # polígono
    corner_radius: float = 0.0  # cantos arredondados (retangular e totem)
    taper: float = 0.0  # inclinação das laterais, graus (0 = reta)
    chamfer: float = 0.0  # largura do chanfro do topo, mm
    chamfer_angle: float = 45.0  # graus em relação à horizontal
    lean: float = 0.0  # totem: inclinação para trás, graus
    center: tuple = (0.0, 0.0, 0.0)  # centro da sola (mm)
    texts: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["center"] = [float(x) for x in self.center]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "BaseSpec":
        names = {f.name for f in fields(cls)}
        kw = {k: v for k, v in d.items() if k in names and k != "texts"}
        if "center" in kw:
            kw["center"] = tuple(float(x) for x in kw["center"])
        spec = cls(**kw)
        spec.texts = [TextSpec.from_dict(t) for t in d.get("texts", [])]
        return spec

    @staticmethod
    def totem() -> "BaseSpec":
        return BaseSpec(shape="totem", width=60.0, depth=8.0, height=90.0, chamfer=2.0, lean=10.0,
                        texts=[TextSpec(face="frente", size=10.0)])

    def default_name(self) -> str:
        base = "Totem" if self.shape == "totem" else "Base"
        first = next((t.text.strip().splitlines()[0] for t in self.texts if t.text.strip()), "")
        return f"{base} - {first[:24]}" if first else base


@dataclass
class BaseResult:
    mesh: trimesh.Trimesh
    spec: BaseSpec
    warnings: list[str]
    volume: float


def _mm(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " mm"


# ------------------------------------------------------------------ forma
def _require_manifold():
    if mf is None:  # pragma: no cover
        raise BaseError("O componente Manifold3D não está instalado.")


def validate_spec(spec: BaseSpec) -> None:
    if spec.shape not in SHAPES:
        raise BaseError(f"Forma desconhecida: {spec.shape}")
    if min(spec.width, spec.height) <= 0 or (spec.shape not in ("redonda",) and spec.depth <= 0):
        raise BaseError("Largura, profundidade e altura precisam ser maiores que zero.")
    if spec.shape == "poligono" and not 3 <= int(spec.sides) <= 24:
        raise BaseError("O polígono precisa ter de 3 a 24 lados.")
    if not 0 <= spec.taper < 80 or not 0 <= spec.lean < 60:
        raise BaseError("Use inclinações entre 0° e 80° (totem: até 60°).")
    if spec.chamfer < 0 or not 5 <= spec.chamfer_angle <= 85:
        raise BaseError("O chanfro precisa ter largura positiva e ângulo entre 5° e 85°.")
    if _chamfer_drop(spec) >= spec.height:
        raise BaseError("O chanfro é mais alto que a peça. Diminua a largura ou o ângulo do chanfro.")
    if _total_inset(spec) >= _half_min_size(spec) - 0.5:
        raise BaseError("A inclinação e o chanfro deixariam o topo sem área. "
                        "Diminua a inclinação, o chanfro ou aumente o tamanho.")


def _chamfer_drop(spec: BaseSpec) -> float:
    return spec.chamfer * math.tan(math.radians(spec.chamfer_angle)) if spec.chamfer > 0 else 0.0


def _taper_inset(spec: BaseSpec) -> float:
    return (spec.height - _chamfer_drop(spec)) * math.tan(math.radians(spec.taper))


def _total_inset(spec: BaseSpec) -> float:
    return _taper_inset(spec) + spec.chamfer


def _half_min_size(spec: BaseSpec) -> float:
    if spec.shape == "redonda":
        return spec.width / 2
    if spec.shape == "poligono":  # apótema
        return spec.width / 2 * math.cos(math.pi / int(spec.sides))
    return min(spec.width, spec.depth) / 2


def footprint(spec: BaseSpec):
    """Contorno 2D da sola, centrado em (0, 0)."""
    _require_manifold()
    w, d = spec.width, spec.depth
    if spec.shape == "redonda":
        return mf.CrossSection.circle(w / 2, CIRCLE_SEGMENTS)
    if spec.shape == "oval":
        return mf.CrossSection.circle(0.5, CIRCLE_SEGMENTS).scale((w, d))
    if spec.shape == "poligono":
        n = int(spec.sides)
        # um lado virado para a frente (-Y), para receber texto
        return mf.CrossSection.circle(w / 2, n).rotate(-90.0 + 180.0 / n)
    r = max(0.0, min(spec.corner_radius, min(w, d) / 2 - 0.01))
    rect = mf.CrossSection.square((w - 2 * r, d - 2 * r), center=True)
    return rect.offset(r, mf.JoinType.Round, circular_segments=64) if r > 0 else rect


def _join(spec: BaseSpec):
    return mf.JoinType.Round if spec.shape in ("redonda", "oval") else mf.JoinType.Miter


def _ring(cs, z: float) -> np.ndarray:
    pts = [p for poly in cs.to_polygons() for p in poly]
    a = np.asarray(pts, float)
    return np.column_stack([a, np.full(len(a), z)])


def body(spec: BaseSpec):
    """Sólido da base (Manifold), sola em z = 0 e centrada na origem."""
    validate_spec(spec)
    sole = footprint(spec)
    h = spec.height
    drop = _chamfer_drop(spec)
    taper_in = _taper_inset(spec)
    join = _join(spec)
    levels = [(sole, 0.0)]
    shoulder = sole.offset(-taper_in, join, circular_segments=CIRCLE_SEGMENTS) if taper_in > 1e-6 else sole
    levels.append((shoulder, h - drop))
    if drop > 1e-6:
        levels.append((sole.offset(-(taper_in + spec.chamfer), join, circular_segments=CIRCLE_SEGMENTS), h))
    pts = np.vstack([_ring(cs, z) for cs, z in levels])
    solid = mf.Manifold.hull_points(pts)
    if spec.lean > 0:  # inclinado para trás (+Y) sem tirar a sola da mesa
        k = math.tan(math.radians(spec.lean))
        solid = solid.transform(np.array([[1, 0, 0, 0], [0, 1, k, 0], [0, 0, 1, 0]], float))
    return solid


def to_trimesh(m) -> trimesh.Trimesh:
    mesh = m.to_mesh64() if hasattr(m, "to_mesh64") else m.to_mesh()
    verts = np.asarray(mesh.vert_properties, dtype=np.float64)[:, :3]
    return trimesh.Trimesh(verts, np.asarray(mesh.tri_verts, dtype=np.int64), process=True)


def from_trimesh(mesh: trimesh.Trimesh):
    cls = getattr(mf, "Mesh64", None) or mf.Mesh
    dtype = np.float64 if cls is getattr(mf, "Mesh64", None) else np.float32
    return mf.Manifold(cls(vert_properties=np.asarray(mesh.vertices, dtype=dtype),
                           tri_verts=np.asarray(mesh.faces, dtype=np.uint32)))


# ------------------------------------------------------------------ faces
@dataclass
class FaceFrame:
    origin: np.ndarray
    u: np.ndarray  # direita na face
    v: np.ndarray  # para cima na face
    n: np.ndarray  # para fora
    outline: np.ndarray  # contorno da face em coordenadas (u, v)
    thickness: float  # espessura da peça medida ao longo da normal

    def matrix(self, lift: float = 0.0) -> np.ndarray:
        o = self.origin + self.n * lift
        return np.column_stack([self.u, self.v, self.n, o])


def face_frame(mesh: trimesh.Trimesh, face: str, shape: str) -> FaceFrame:
    if face not in FACES:
        raise BaseError(f"Face desconhecida: {face}")
    label, direction = FACES[face]
    if face != "topo" and shape not in FLAT_SIDE_SHAPES:
        raise BaseError(f"Texto na face “{label}” só em formas com laterais retas "
                        "(retangular, polígono e totem). Nas redondas e ovais use o topo.")
    want = np.asarray(direction, float)
    normals = mesh.facets_normal
    if not len(normals):
        raise BaseError("Não foi possível encontrar as faces da base.")
    score = normals @ want
    ok = np.where(score > 0.6)[0]
    if not len(ok):
        raise BaseError(f"A forma não tem uma face plana virada para “{label}”.")
    idx = ok[np.argmax(mesh.facets_area[ok] * score[ok])]
    n = normals[idx] / np.linalg.norm(normals[idx])
    up = np.array([0.0, 1.0, 0.0]) if abs(n[2]) > 0.9 else np.array([0.0, 0.0, 1.0])
    if abs(n[2]) > 0.9:
        u = np.array([1.0, 0.0, 0.0]) if n[2] > 0 else np.array([-1.0, 0.0, 0.0])
        v = np.cross(n, u)
    else:
        u = np.cross(up, n)
        u /= np.linalg.norm(u)
        v = np.cross(n, u)
    vids = np.unique(mesh.faces[mesh.facets[idx]])
    pts = mesh.vertices[vids]
    plane_pt = pts.mean(axis=0)
    uv = np.column_stack([(pts - plane_pt) @ u, (pts - plane_pt) @ v])
    center_uv = (uv.min(axis=0) + uv.max(axis=0)) / 2
    origin = plane_pt + u * center_uv[0] + v * center_uv[1]
    uv = uv - center_uv
    try:
        from scipy.spatial import ConvexHull
        outline = uv[ConvexHull(uv).vertices]
    except Exception:  # noqa: BLE001
        outline = uv
    proj = mesh.vertices @ n
    return FaceFrame(origin, u, v, n, outline, float(proj.max() - proj.min()))


# ------------------------------------------------------------------ texto
def text_section(t: TextSpec):
    """Contorno 2D do texto já girado e deslocado na face."""
    _require_manifold()
    try:
        out = text_outline(t.text, t.font, t.size, t.spacing, t.align)
    except FontError as exc:
        raise BaseError(str(exc)) from exc
    if not out.contours:
        return None, out
    cs = mf.CrossSection([c.tolist() for c in out.contours], mf.FillRule.NonZero)
    if t.rotation:
        cs = cs.rotate(t.rotation)
    return cs.translate((t.offset_u, t.offset_v)), out


def thin_fraction(cs, min_feature: float = MIN_FEATURE_MM) -> float:
    """Fração da área das letras mais fina que ``min_feature`` (abertura morfológica)."""
    area = cs.area()
    if area <= 0:
        return 0.0
    r = min_feature / 2
    opened = cs.offset(-r, mf.JoinType.Round, circular_segments=16).offset(r, mf.JoinType.Round,
                                                                         circular_segments=16)
    return max(0.0, 1.0 - opened.area() / area)


def check_text(t: TextSpec, cs, frame: FaceFrame, n: int) -> list[str]:
    warns = []
    first = t.text.strip().splitlines()[0] if t.text.strip() else ""
    who = f"Texto {n} (“{first[:20]}”)"
    if t.size < 3:
        warns.append(f"{who}: letras com menos de 3 mm costumam ficar ilegíveis na impressão.")
    if thin_fraction(cs) > 0.12:
        warns.append(f"{who}: partes das letras têm menos de {_mm(MIN_FEATURE_MM)} e podem não sair. "
                     "Aumente o tamanho ou use uma fonte mais grossa (Bold/Black).")
    face_cs = mf.CrossSection([frame.outline.tolist()], mf.FillRule.NonZero)
    if (cs - face_cs).area() > 0.01 * max(cs.area(), 1e-9):
        warns.append(f"{who}: passa da borda da face. Diminua o tamanho ou ajuste a posição.")
    if t.mode == "relevo" and t.depth > 3 * t.size:
        warns.append(f"{who}: relevo muito alto para o tamanho das letras; pode quebrar.")
    return warns


def build_base(spec: BaseSpec) -> BaseResult:
    """Gera a malha final (pesado: rodar em segundo plano). Lança BaseError."""
    _require_manifold()
    solid = body(spec)
    shape_mesh = to_trimesh(solid)
    warnings: list[str] = []
    reliefs, engravings = [], []
    for i, t in enumerate(spec.texts, start=1):
        if not t.text.strip():
            continue
        if t.depth <= 0 or t.size <= 0:
            raise BaseError(f"Texto {i}: tamanho e profundidade precisam ser maiores que zero.")
        frame = face_frame(shape_mesh, t.face, spec.shape)
        cs, outline = text_section(t)
        if outline.missing:
            warnings.append(f"Texto {i}: a fonte não tem os caracteres {' '.join(outline.missing)}; "
                            "eles ficaram em branco.")
        if cs is None or cs.is_empty():
            continue
        if t.mode == "gravado" and t.depth >= frame.thickness - MIN_FEATURE_MM:
            raise BaseError(f"Texto {i}: a gravação ({_mm(t.depth)}) atravessaria a peça "
                            f"({_mm(frame.thickness)} de espessura nessa direção).")
        warnings += check_text(t, cs, frame, i)
        if t.mode == "gravado":
            solid_t = mf.Manifold.extrude(cs, t.depth + 0.5).transform(frame.matrix(-t.depth))
            engravings.append(solid_t)
        else:
            solid_t = mf.Manifold.extrude(cs, t.depth + EMBED_MM).transform(frame.matrix(-EMBED_MM))
            reliefs.append(solid_t)
    if reliefs:
        solid = mf.Manifold.batch_boolean([solid] + reliefs, mf.OpType.Add)
    if engravings:
        solid = solid - mf.Manifold.batch_boolean(engravings, mf.OpType.Add)
    if solid.status() != mf.Error.NoError or solid.is_empty():
        raise BaseError("A geometria da base não ficou válida. Tente outra fonte ou tamanho.")
    cx, cy, cz = (float(x) for x in spec.center)
    solid = solid.translate((cx, cy, cz))
    mesh = to_trimesh(solid)
    if not mesh.is_watertight or mesh.volume <= 0:
        raise BaseError("A base gerada não ficou fechada. Tente outra fonte ou tamanho.")
    loose = len(solid.decompose())
    if loose > 1:
        warnings.append(f"A peça ficou com {loose} partes soltas (por exemplo, texto fora da base).")
    return BaseResult(mesh=mesh, spec=spec, warnings=warnings, volume=float(mesh.volume))


def spec_for_part(bounds, margin: float = 10.0) -> BaseSpec:
    """Sugere uma base sob uma peça: um pouco maior que a pegada e encostada embaixo."""
    lo, hi = np.asarray(bounds, float)
    w = math.ceil((hi[0] - lo[0] + margin) / 5) * 5
    d = math.ceil((hi[1] - lo[1] + margin) / 5) * 5
    h = 8.0
    spec = BaseSpec(width=float(w), depth=float(d), height=h, chamfer=1.0,
                    center=(float((lo[0] + hi[0]) / 2), float((lo[1] + hi[1]) / 2), float(lo[2] - h)))
    spec.texts = [TextSpec(face="frente", size=min(5.0, h * 0.6), depth=0.6)]
    return spec
