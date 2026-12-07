"""MobileSAM (modelo aberto, Apache 2.0) rodando no processador com onnxruntime.

Os arquivos ``mobile_sam_encoder.onnx`` e ``mobile_sam_decoder.onnx`` ficam em
``assets/models`` (gerados por ``tools/export_sam_onnx.py`` na hora de montar o
executável). Sem eles, ``available()`` devolve False e o programa segue só com a geometria.
"""
from __future__ import annotations

import os
import threading

import numpy as np

MEAN = np.array([123.675, 116.28, 103.53], np.float32)
STD = np.array([58.395, 57.12, 57.375], np.float32)
SIDE = 1024


def models_dir() -> str:
    from ..interface.theme import ASSETS
    return os.path.normpath(os.path.join(ASSETS, "models"))


def _paths(folder=None):
    folder = folder or models_dir()
    return (os.path.join(folder, "mobile_sam_encoder.onnx"), os.path.join(folder, "mobile_sam_decoder.onnx"))


def available(folder=None) -> bool:
    try:
        import onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return all(os.path.exists(p) for p in _paths(folder))


class Embedding:
    def __init__(self, data: np.ndarray, size: tuple[int, int], scale: float):
        self.data = data  # (1, 256, 64, 64)
        self.size = size  # (altura, largura) da imagem original
        self.scale = scale  # imagem original -> 1024


class Sam:
    _shared = None
    _lock = threading.Lock()

    def __init__(self, folder=None, threads: int | None = None):
        import onnxruntime as ort
        enc, dec = _paths(folder)
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = threads or max(1, (os.cpu_count() or 2))
        opt.log_severity_level = 3
        self.encoder = ort.InferenceSession(enc, opt, providers=["CPUExecutionProvider"])
        self.decoder = ort.InferenceSession(dec, opt, providers=["CPUExecutionProvider"])

    @classmethod
    def shared(cls) -> "Sam":
        with cls._lock:
            if cls._shared is None:
                cls._shared = cls()
            return cls._shared

    def embed(self, image: np.ndarray) -> Embedding:
        h, w = image.shape[:2]
        scale = SIDE / max(h, w)
        nh, nw = int(round(h * scale)), int(round(w * scale))
        img = image[:, :, :3].astype(np.float32)
        if (nh, nw) != (h, w):
            from PIL import Image
            img = np.asarray(Image.fromarray(image[:, :, :3]).resize((nw, nh), Image.BILINEAR), np.float32)
        x = np.zeros((SIDE, SIDE, 3), np.float32)
        x[:nh, :nw] = (img - MEAN) / STD
        x = x.transpose(2, 0, 1)[None]
        out = self.encoder.run(None, {"image": x})[0]
        return Embedding(out, (h, w), scale)

    def low_res(self, emb: Embedding, points, labels):
        """Lote de pedidos de uma vez. points (B, N, 2) em pixels da imagem original, labels (B, N)
        (1 = dentro, 0 = fora). Devolve logits (B, 4, 256, 256) no quadro 1024 e notas (B, 4)."""
        pts = np.asarray(points, np.float32).reshape(len(points), -1, 2) * emb.scale
        lab = np.asarray(labels, np.float32).reshape(len(points), -1)
        b = len(pts)
        pts = np.concatenate([pts, np.zeros((b, 1, 2), np.float32)], axis=1)
        lab = np.concatenate([lab, -np.ones((b, 1), np.float32)], axis=1)
        low, iou = self.decoder.run(None, {"image_embeddings": emb.data, "point_coords": pts,
                                           "point_labels": lab})
        return low, iou

    def upscale(self, emb: Embedding, low: np.ndarray) -> np.ndarray:
        """Logits 256x256 -> tamanho da imagem original (bilinear), como no SAM."""
        from scipy.ndimage import zoom
        h, w = emb.size
        big = zoom(low.astype(np.float32), (1024 / low.shape[-2], 1024 / low.shape[-1]), order=1)
        nh, nw = int(round(h * emb.scale)), int(round(w * emb.scale))
        big = big[:nh, :nw]
        if (nh, nw) != (h, w):
            big = zoom(big, (h / nh, w / nw), order=1)
        return big

    def masks(self, emb: Embedding, points, labels):
        """Um pedido (vários pontos). Devolve (máscaras (4, h, w) bool, notas (4,), logits)."""
        low, iou = self.low_res(emb, np.asarray(points, np.float32)[None], np.asarray(labels, np.float32)[None])
        logits = np.stack([self.upscale(emb, m) for m in low[0]])
        return logits > 0.0, iou[0], logits
