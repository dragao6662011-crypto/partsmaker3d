# PartsMaker 3D

Programa desktop para separar modelos 3D (principalmente personagens gerados por
IA, como no Tencent Hunyuan3D) em peças, criar encaixes e exportar STL pronto
para o fatiador, sem precisar dominar Blender ou modelagem.

![Janela principal](docs/img/janela_principal.png)

**Versão atual: 0.2.0 (Etapa 2 - Cortes).** Veja o plano completo em
[docs/ARQUITETURA.md](docs/ARQUITETURA.md).

## O que já funciona

* Importar **STL, OBJ, GLB, glTF, PLY e 3MF** (inclusive arquivos com várias malhas, cada uma vira uma peça).
* **Assistente de importação**: analisa a malha e pergunta
  "Encontramos N problemas. Corrigir automaticamente?". Corrige numa cópia: o original fica guardado.
* Detecção de modelo sem unidade (típico de IA) e de eixo Y para cima (GLB), com ajuste de altura
  e "deixar em pé" em um clique. A proporção nunca é alterada.
* Análise de malha: buracos, superfície aberta, geometria não-manifold, normais invertidas ou
  inconsistentes, faces degeneradas e duplicadas, fragmentos soltos, componentes desconectados.
* Correção: une vértices coincidentes, remove faces sem área e duplicadas, fecha buracos
  (com limite de tamanho configurável), corrige normais, remove fragmentos (opcional).
  Relatório **antes/depois**.
* Visualizador 3D: girar, zoom, mover, vistas frente/lateral/topo/isométrica, grade da mesa,
  réguas em mm, arestas da malha, seleção de peças com clique.
* Lista de peças: renomear, mostrar/ocultar, cor, excluir; propriedades (dimensões, volume, área).
* Unidade de exibição mm/cm/m (a geometria e a exportação ficam sempre em mm).
* Separar componentes desconectados em peças.
* Girar 90°, apoiar na mesa, definir tamanho (altura, fator ou conversão cm/m), restaurar original.
* **Desfazer/refazer** de todas as operações, com painel de histórico.
* **Salvar/abrir projeto** `.pm3d` (inclui o arquivo original e as peças sem perda de precisão).
* **Exportar** STL/3MF/OBJ com checagem final e estrutura `Original/ Pecas/ Projeto/`.
* Arrastar e soltar arquivos na janela, atalhos de teclado, logs de erro.

### Corte por plano (Etapa 2)

![Corte por plano](docs/img/corte_previa.png)

* Selecione uma peça e clique em **Corte por plano** (atalho **C**).
* Escolha o eixo: **Horizontal (Z)** para cabeça, cintura e pernas; **Lateral (X)** para braços;
  **Frente/trás (Y)**.
* Ajuste a **posição** (barra ou valor em mm) e duas **inclinações**, ou arraste o plano laranja
  direto no 3D (o centro move, a seta gira).
* A **prévia** pinta as duas partes com cores diferentes e mostra o tamanho da seção do corte.
  **Inverter lado** troca qual parte fica com o nome e a cor originais.
* **Cortar** (Enter) ou **Cancelar** (Esc). Nada muda no projeto antes de confirmar.
* As duas peças saem **fechadas** (a superfície do corte é preenchida) e são verificadas:
  geometria separada, tampas fechadas, soma dos volumes igual ao original e escala mantida.
  Se alguma verificação falhar, o corte não é aplicado.
* Peças com buracos não podem ser cortadas com segurança: o programa oferece corrigir a malha antes.
* O corte entra no histórico (Ctrl+Z desfaz) e fica registrado no projeto.

Corte por seleção, encaixes e Modo Funko aparecem na barra lateral desativados, com a etapa em que
serão entregues.

## Como executar no Windows 10/11

1. Instale o [Python 3.11](https://www.python.org/downloads/release/python-3119/)
   (marque "Add python.exe to PATH").
2. Baixe este repositório (botão **Code → Download ZIP**) e extraia.
3. Dê dois cliques em **`executar.bat`**. Na primeira vez ele instala as dependências
   (alguns minutos); depois abre direto.

Pelo terminal:

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py                      :: ou: python main.py modelo.glb
```

Experimente com os exemplos em `assets/samples/`:

* `boneco_teste.glb`: personagem como sai de uma IA (sem unidade, Y para cima);
* `boneco_com_defeitos.stl`: mesmo boneco com buracos, faces invertidas e duplicadas;
* `pecas_separadas.obj`: boneco com espada e base desconectadas.

## Teste: gerar modelo 3D a partir de uma foto (protótipo)

Usa a IA **TripoSG** (licença MIT) pelo servidor público e gratuito do Hugging Face.
Ainda não faz parte do programa: é um teste para avaliar a qualidade.

1. Arraste uma foto (JPG/PNG, boneco de frente, fundo simples) em cima de `gerar_3d_da_foto.bat`.
2. Espere de 1 a 3 minutos. Saem, na pasta da foto, `<nome>_sem_fundo.png`, `<nome>_ia.glb`
   e `<nome>.stl` (em pé, 100 mm de altura), que pode ser aberto no PartsMaker 3D.
3. Opções pela linha de comando: `python tools/foto_para_3d.py foto.jpg --altura 120 --seed 3`.

A foto é enviada ao Hugging Face. O servidor grátis tem fila e cota diária de GPU; com um token
grátis (huggingface.co/settings/tokens, tipo "Read") passado em `--token` ou na variável `HF_TOKEN`
a cota aumenta.

## Atalhos

| Ação | Atalho |
|---|---|
| Novo / Abrir / Salvar | Ctrl+N / Ctrl+O / Ctrl+S |
| Importar / Exportar | Ctrl+I / Ctrl+E |
| Desfazer / Refazer | Ctrl+Z / Ctrl+Y |
| Analisar / Corrigir malha | Ctrl+M / Ctrl+R |
| Corte por plano / Cortar / Cancelar | C / Enter / Esc |
| Vistas frente / lateral / topo / iso | 1 / 3 / 7 / 0 |
| Enquadrar / Arestas / Mesa / Medidas | F / W / G / R |
| Renomear / Ocultar / Mostrar todas / Excluir | F2 / H / Alt+H / Del |

No visualizador: botão esquerdo gira, roda dá zoom, botão do meio (ou Shift+esquerdo) move,
clique seleciona uma peça (Ctrl+clique adiciona à seleção).

## Desenvolvimento

```bash
pip install -r requirements-dev.txt
python -m pytest                    # no Linux sem tela: xvfb-run -a python -m pytest
python tools/make_test_models.py    # regenera assets/samples
```

## Licenças das dependências

PySide6 (LGPL-3.0), VTK (BSD-3), PyVista e pyvistaqt (MIT), trimesh (MIT),
NumPy/SciPy/NetworkX/lxml (BSD-3), Manifold3D (Apache-2.0).
Todas permitem distribuição comercial. PyMeshLab (GPL-3.0) foi evitado de propósito.
