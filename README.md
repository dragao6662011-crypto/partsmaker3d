# PartsMaker 3D

Programa desktop para separar modelos 3D (principalmente personagens gerados por
IA, como no Tencent Hunyuan3D) em peças, criar encaixes e exportar STL pronto
para o fatiador, sem precisar dominar Blender ou modelagem.

![Janela principal](docs/img/janela_principal.png)

**Versão atual: 0.4.0 (Etapa 4 - Modo Funko).** Veja o plano completo em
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

### Encaixes (Etapa 3)

![Encaixes](docs/img/encaixes_sugestao.png)

Depois de cortar, clique em **Criar encaixes** (atalho **J**). Nada muda no projeto antes de **Aplicar**.

1. **Analisar**: o programa mede a superfície de contato entre as duas peças (área, formato,
   maior círculo que cabe, inclinação) e quanta profundidade há em cada lado.
2. **Escolher**: aparecem sugestões já dimensionadas para caber (★ = recomendada). Contato
   redondo (pescoço) recebe pino com chave antirrotação ou dois pinos; contato alongado recebe pino
   retangular; corte que pega duas regiões (as duas pernas) recebe um encaixe em cada. Também há
   pino cilíndrico, cônico e ímãs (furos para ímãs de neodímio). Se nada cabe com segurança, o
   programa avisa e não propõe nada que enfraqueça a peça.
3. **Ajustar** (opcional): tipo, em qual peça fica o pino, material/perfil, folga, parede mínima,
   e o tamanho e posição de cada encaixe na tabela. A prévia mostra o pino em laranja e a cavidade em azul.
4. **Gerar e validar**: o pino é unido a uma peça e a cavidade (com a folga) é subtraída da outra. A
   validação confere: pino na peça certa, cavidade subtraída, sem interferência, folga correta,
   não fura a superfície externa, parede mínima respeitada, encaixes sem colisão entre si, peças
   montam na direção certa e continuam fechadas. Só com tudo aprovado o botão **Aplicar** libera.
5. **Trocar depois**: volte em Criar encaixes e escolha outro tipo; o corte não precisa ser refeito.
   "Remover encaixes" devolve as peças ao corte original. Tudo entra no Desfazer.

**Perfis de tolerância** (botão Perfis… ou menu Ferramentas): PLA, PETG, ABS/ASA, TPU e Resina, com
folga deslizante, folga de pressão, folga de fundo e parede mínima. Dá para criar perfis próprios. TPU
nunca recebe ajuste de pressão automático. **Gerar peça de calibração** exporta uma placa com 8 furos
(folgas de 0,05 a 0,40 mm, marcadas com pontinhos) e uma barra de pinos: imprima, veja qual furo
encaixa do jeito que você quer e salve essa folga no seu perfil.

**Vistas de montagem** (só desenho, não mudam as peças):
**Explodir** (X) afasta as peças para ver como encaixam; **Ver por dentro** (V) corta o desenho ao meio
de frente para a câmera e mostra o pino dentro da cavidade, com a folga.

| Vista em corte | Vista explodida |
|---|---|
| ![Vista em corte](docs/img/encaixes_vista_corte.png) | ![Vista explodida](docs/img/encaixes_explodida.png) |

Mover ou girar as peças juntas leva os encaixes junto. Mudar a escala transforma os encaixes em
geometria fixa (a folga mudaria de tamanho), e o programa deixa de tratá-los como editáveis.

### Modo Funko (Etapa 4)

![Modo Funko](docs/img/funko_sugestoes.png)

Clique em **Modo Funko** (atalho **K**) com o personagem selecionado.

* O programa procura sozinho onde separar e mostra cada corte como um plano colorido:
  **cabeça** no pescoço (a parte mais fina entre cabeça e corpo), **braços** nos ombros (onde o
  tronco termina) e **pernas** no quadril (logo abaixo de onde as pernas se separam). Partes soltas
  (espada, base, acessórios) viram peças separadas.
* Nem todo personagem é igual: se uma região não aparece com clareza (braço colado ao corpo, personagem
  sentado ou de vestido), ela não é sugerida e o painel explica por quê. Nada é inventado.
* Marque ou desmarque cada corte e clique num deles para ajustar posição e inclinação.
* **Separar peças** (Enter) faz todos os cortes de uma vez, com nomes prontos: Cabeça, Corpo,
  Braço direito/esquerdo, Perna direita/esquerda (direito e esquerdo do personagem, olhando de frente).
  Cada peça é verificada e sai fechada. Um único Ctrl+Z desfaz tudo.
* Em seguida abre a tela de encaixes, com uma junta para cada ligação (Cabeça ↔ Corpo, Corpo ↔ cada
  perna…). Só aparecem sugestões de encaixe que passaram na validação.

![Resultado do Modo Funko](docs/img/funko_resultado.png)

O corte por seleção de regiões (pincel) aparece desativado e fica para a Etapa 5.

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

## Atalhos

| Ação | Atalho |
|---|---|
| Novo / Abrir / Salvar | Ctrl+N / Ctrl+O / Ctrl+S |
| Importar / Exportar | Ctrl+I / Ctrl+E |
| Desfazer / Refazer | Ctrl+Z / Ctrl+Y |
| Analisar / Corrigir malha | Ctrl+M / Ctrl+R |
| Corte por plano / Cortar / Cancelar | C / Enter / Esc |
| Modo Funko / Criar encaixes | K / J |
| Explodir / Ver por dentro | X / V |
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
