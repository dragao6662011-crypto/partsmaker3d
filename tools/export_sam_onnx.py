"""Converte o MobileSAM (Apache 2.0) para ONNX, para rodar no programa só com onnxruntime.

Usado na geração do executável (precisa de torch + timm só nessa hora):

    git clone https://github.com/ChaoningZhang/MobileSAM  (commit f706ad9)
    python tools/export_sam_onnx.py --repo MobileSAM --out assets/models

Gera ``mobile_sam_encoder.onnx`` (imagem 1024x1024 -> embedding 256x64x64) e
``mobile_sam_decoder.onnx`` (embedding + lote de cliques -> 4 máscaras 256x256 + notas).
"""
from __future__ import annotations

import argparse
import os
import sys
import warnings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="pasta do clone do MobileSAM")
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-quantize", action="store_true")
    args = ap.parse_args()
    sys.path.insert(0, os.path.abspath(args.repo))
    warnings.filterwarnings("ignore")

    import torch
    from mobile_sam import sam_model_registry
    from mobile_sam.utils.onnx import SamOnnxModel

    os.makedirs(args.out, exist_ok=True)
    sam = sam_model_registry["vit_t"](checkpoint=os.path.join(args.repo, "weights", "mobile_sam.pt"))
    sam.eval()

    class Encoder(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.enc = m.image_encoder

        def forward(self, x):  # x: 1x3x1024x1024 já normalizada
            return self.enc(x)

    enc_path = os.path.join(args.out, "mobile_sam_encoder.onnx")
    with torch.no_grad():
        torch.onnx.export(Encoder(sam), torch.randn(1, 3, 1024, 1024), enc_path, opset_version=17,
                          input_names=["image"], output_names=["embedding"], dynamo=False)

    base = SamOnnxModel(sam, return_single_mask=False)

    class Decoder(torch.nn.Module):
        """Vários pedidos de uma vez (lote B): devolve as máscaras em 256x256 (logits) e as notas."""

        def __init__(self, b):
            super().__init__()
            self.b = b

        def forward(self, image_embeddings, point_coords, point_labels):
            sparse = self.b._embed_points(point_coords, point_labels)
            dense = self.b.model.prompt_encoder.no_mask_embed.weight.reshape(1, -1, 1, 1).expand(1, -1, 64, 64)
            masks, scores = self.b.model.mask_decoder.predict_masks(
                image_embeddings=image_embeddings,
                image_pe=self.b.model.prompt_encoder.get_dense_pe(),
                sparse_prompt_embeddings=sparse,
                dense_prompt_embeddings=dense,
            )
            return masks, scores

    inputs = {
        "image_embeddings": torch.randn(1, 256, 64, 64),
        "point_coords": torch.randint(0, 1024, (4, 2, 2), dtype=torch.float),
        "point_labels": torch.randint(0, 2, (4, 2), dtype=torch.float),
    }
    dec_path = os.path.join(args.out, "mobile_sam_decoder.onnx")
    with torch.no_grad():
        torch.onnx.export(Decoder(base), tuple(inputs.values()), dec_path, opset_version=17,
                          input_names=list(inputs), output_names=["low_res_masks", "iou_predictions"],
                          dynamic_axes={"point_coords": {0: "b", 1: "n"}, "point_labels": {0: "b", 1: "n"},
                                        "low_res_masks": {0: "b"}, "iou_predictions": {0: "b"}},
                          dynamo=False)

    if not args.no_quantize:
        from onnxruntime.quantization import QuantType, quantize_dynamic
        tmp = enc_path + ".q"
        quantize_dynamic(enc_path, tmp, weight_type=QuantType.QUInt8)
        os.replace(tmp, enc_path)
    for p in (enc_path, dec_path):
        print(p, f"{os.path.getsize(p) / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
