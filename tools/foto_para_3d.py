"""Protótipo: gera um modelo 3D a partir de UMA foto usando o TripoSG (licença MIT)
no Space público e gratuito do Hugging Face (VAST-AI/TripoSG).

Uso (no Windows, mais fácil pelo gerar_3d_da_foto.bat):

    python tools/foto_para_3d.py minha_foto.jpg
    python tools/foto_para_3d.py minha_foto.jpg --altura 120 --saida pasta_saida
    python tools/foto_para_3d.py minha_foto.jpg --token hf_xxx     (cota maior)

Saída (na pasta da foto, ou em --saida):
    <nome>_sem_fundo.png   foto com o fundo removido (o que a IA "viu")
    <nome>_ia.glb          malha original devolvida pela IA
    <nome>.stl             malha em mm, em pé, com a altura pedida, pronta para
                           abrir no PartsMaker 3D

Observações
* Só para TESTE. O Space é gratuito e compartilhado: pode estar em fila, dormindo
  ou sem cota de GPU (ZeroGPU). Sem conta, a cota diária é pequena; com um token
  grátis do Hugging Face (https://huggingface.co/settings/tokens, tipo "Read") ela
  aumenta. O token também pode vir da variável de ambiente HF_TOKEN.
* A foto é enviada para o servidor do Hugging Face.
* Gera só a forma (sem textura), que é o que importa para impressão 3D.
"""
from __future__ import annotations

import argparse
import math
import os
import shutil
import sys
import time
from pathlib import Path

SPACE = "VAST-AI/TripoSG"


def _caminho(resultado) -> str:
    """O gradio_client devolve caminho em str, dict ou lista, conforme o componente."""
    if isinstance(resultado, (list, tuple)):
        resultado = resultado[0]
    if isinstance(resultado, dict):
        resultado = resultado.get("path") or resultado.get("value") or resultado.get("name")
    if not resultado or not os.path.exists(str(resultado)):
        raise RuntimeError(f"O servidor não devolveu um arquivo válido: {resultado!r}")
    return str(resultado)


def gerar(foto: Path, saida: Path, altura_mm: float, token: str | None,
          passos: int, faces: int, seed: int) -> Path:
    try:
        from gradio_client import Client, handle_file
    except ImportError:
        sys.exit("Falta o gradio_client. Rode:  pip install -r requirements-ia.txt")
    import trimesh

    saida.mkdir(parents=True, exist_ok=True)
    nome = foto.stem

    print(f"Conectando ao Space {SPACE} no Hugging Face...")
    client = Client(SPACE, token=token or None, verbose=False)

    # O Space cria uma pasta por sessão no evento de carregamento da página.
    # Pelo cliente esse evento não roda sozinho, então chamamos direto (se existir).
    try:
        client.predict(api_name="/start_session")
    except Exception:
        pass

    inicio = time.time()
    print("1/3 Removendo o fundo da foto...")
    seg = _caminho(client.predict(handle_file(str(foto)), api_name="/run_segmentation"))
    seg_png = saida / f"{nome}_sem_fundo.png"
    shutil.copy(seg, seg_png)

    print("2/3 Gerando a malha 3D (pode levar 1 a 3 minutos, ou mais se houver fila)...")
    try:
        glb = _caminho(client.predict(handle_file(str(seg_png)), seed, passos, 7.0, True, faces,
                                      api_name="/image_to_3d"))
    except Exception as erro:
        print(f"   /image_to_3d falhou ({erro}). Tentando o fluxo completo /run_full...")
        res = client.predict(handle_file(str(foto)), api_name="/run_full")
        glb = _caminho(res[1])
    glb_ia = saida / f"{nome}_ia.glb"
    shutil.copy(glb, glb_ia)
    print(f"   pronto em {time.time() - inicio:.0f} s")

    print("3/3 Convertendo para STL em mm...")
    malha = trimesh.load(glb_ia, force="mesh")
    # GLB vem com Y para cima e sem unidade: deita para Z para cima (padrão do fatiador).
    malha.apply_transform(trimesh.transformations.rotation_matrix(
        math.pi / 2, [1, 0, 0]))
    malha.apply_scale(altura_mm / malha.extents[2])
    malha.apply_translation([-malha.bounds[:, 0].mean(), -malha.bounds[:, 1].mean(),
                             -malha.bounds[0, 2]])
    stl = saida / f"{nome}.stl"
    malha.export(stl)

    x, y, z = malha.extents
    print()
    print(f"Arquivo pronto: {stl}")
    print(f"  tamanho: {x:.1f} x {y:.1f} x {z:.1f} mm")
    print(f"  triângulos: {len(malha.faces):,}".replace(",", "."))
    print(f"  fechada (sem buracos): {'sim' if malha.is_watertight else 'não, o PartsMaker corrige ao importar'}")
    return stl


def main() -> None:
    p = argparse.ArgumentParser(description="Foto -> modelo 3D (TripoSG no Hugging Face, teste)")
    p.add_argument("foto", type=Path, help="foto JPG/PNG do boneco, de frente, fundo simples")
    p.add_argument("--altura", type=float, default=100.0, help="altura final em mm (padrão 100)")
    p.add_argument("--saida", type=Path, default=None, help="pasta de saída (padrão: a da foto)")
    p.add_argument("--token", default=os.environ.get("HF_TOKEN"), help="token do Hugging Face (opcional)")
    p.add_argument("--passos", type=int, default=50, help="passos de geração, 8 a 50 (padrão 50)")
    p.add_argument("--faces", type=int, default=200000, help="triângulos da malha final (padrão 200000)")
    p.add_argument("--seed", type=int, default=0, help="semente; mude para ter outra variação")
    a = p.parse_args()

    if not a.foto.is_file():
        sys.exit(f"Foto não encontrada: {a.foto}")
    try:
        gerar(a.foto, a.saida or a.foto.parent, a.altura, a.token, a.passos, a.faces, a.seed)
    except Exception as erro:  # mensagem amigável para quem roda pelo .bat
        texto = str(erro)
        print(f"\nERRO: {texto}")
        if "quota" in texto.lower() or "gpu" in texto.lower():
            print("A cota grátis de GPU do Hugging Face acabou. Tente mais tarde ou use --token.")
        elif "sleep" in texto.lower() or "runtime" in texto.lower():
            print("O Space está dormindo ou fora do ar. Abra https://huggingface.co/spaces/"
                  f"{SPACE} no navegador para acordá-lo e tente de novo.")
        sys.exit(1)


if __name__ == "__main__":
    main()
