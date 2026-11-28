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

    def masks(self, emb: Embedding, points, labels):
        """Pontos (coluna, linha) na imagem original; rótulos 1 = dentro, 0 = fora.

        Devolve (máscaras (3, h, w) bool, notas (3,)), da menor para a maior região.
        """
        pts = np.asarray(points, np.float32).reshape(-1, 2) * emb.scale
        lab = np.asarray(labels, np.float32).reshape(-1)
        pts = np.concatenate([pts, np.zeros((1, 2), np.float32)])[None]
        lab = np.concatenate([lab, np.array([-1], np.float32)])[None]
        out = self.decoder.run(None, {
            "image_embeddings": emb.data,
            "point_coords": pts,
            "point_labels": lab,
            "mask_input": np.zeros((1, 1, 256, 256), np.float32),
            "has_mask_input": np.zeros(1, np.float32),
            "orig_im_size": np.array(emb.size, np.float32),
        })
        masks, iou = out[0][0], out[1][0]
        return masks > 0.0, iou, masks
