# PartsMaker 3D

Programa desktop para separar modelos 3D (principalmente personagens gerados por
IA, como no Tencent Hunyuan3D) em peças, criar encaixes e exportar STL pronto
para o fatiador, sem precisar dominar Blender ou modelagem.

![Janela principal](docs/img/janela_principal.png)

**Versão atual: 0.4.2 (Etapa 4 - Separar em partes + separar pelas cores do arquivo + bases, totens e textos).** Veja o plano completo em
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

No topo do painel fica a **lista de ligações** (pescoço, ombros, pernas, base…). Marque a caixinha
das ligações que devem receber encaixe; as que têm sugestão segura já vêm marcadas ("Marcar todas" e
"Desmarcar todas" ajudam). Clique no nome de uma ligação para ver e ajustar o encaixe dela. **Gerar e
validar** e **Aplicar** valem para todas as marcadas de uma vez (um único Ctrl+Z desfaz todas), e
cada ligação mostra se foi aprovada (✓) ou não (✗). As não aprovadas ficam sem encaixe e o motivo
aparece ao clicar nelas.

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
   montam na direção certa e continuam fechadas. **Aplicar** libera quando pelo menos uma ligação
   marcada é aprovada.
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

### Separar em partes, pintando (Etapa 4)

![Separar em partes](docs/img/partes_pintura.png)

Selecione o personagem e clique em **Separar em partes** (atalho **K**). Serve para qualquer
personagem de pé (Funko, boneco, figura).

1. **O programa já pinta cada parte de uma cor**. Com a IA (versão para Windows), a sugestão vem no
   formato mais comum para imprimir: **Cabeça** (com o cabelo), **Corpo** (com os braços e o que eles
   seguram), **Pernas** (calça e sapatos juntos) e **Base** (só se houver uma placa embaixo), com as
   bordas conferidas pela IA olhando o modelo de 11 ângulos (até 1 minuto em modelos grandes). Sem a
   IA, a geometria separa cabeça, corpo, braços, pernas, base e acessórios soltos. Se alguma parte não aparece com clareza (braço colado ao corpo, personagem
   sentado ou de vestido), ela não é inventada e o painel avisa.
2. **Confira e corrija**. O botão esquerdo pinta com a cor escolhida na lista e o botão direito gira o modelo.
   * **Pincel**: pinta onde você arrasta; o tamanho é ajustável e ele não vaza para o outro lado de
     partes finas.
   * **Pincel inteligente**: para nas dobras da malha (bom para seguir a borda do cabelo, da roupa
     ou do sapato). "Dobras" ajusta a sensibilidade.
   * **Balde**: clique e ele preenche a região inteira daquela cor até as dobras.
   * **Retângulo** e **Laço**: pintam tudo o que está virado para você dentro da área desenhada.
   * **Contorno**: passe o mouse sobre a peça e aparece uma linha reta amarela (um corte plano) que dá
     a volta só naquela parte (perna, bota, braço). Por padrão a linha é **horizontal** (nível do chão);
     em "Linha" dá para escolher **Vertical** (de frente para você) ou **Automática** (atravessa a peça),
     e o controle "Inclinar" (ou as teclas **[** e **]**) gira a linha na tela. Clique num limite (a linha
     fica azul) e depois no outro: tudo entre os dois fica com a cor escolhida. O painel mostra o passo
     atual e, se não der para pintar, explica o motivo em vez de não fazer nada. Para pontas (mão, pé, bico do
     chapéu), marque "Contorno até a ponta", clique no limite e depois do lado que quer pintar. Na
     hora de separar, a peça é cortada exatamente nesse plano, reto e simétrico. Esc cancela.
   * **Clique IA**: clique numa parte (calça, cabelo, braço, sapato, objeto na mão) e a IA a reconhece
     inteira, inclusive o lado de trás, e pinta com a cor escolhida. Ela usa o ângulo que você está vendo
     (de frente, a calça aparece inteira) e nunca pega o boneco todo. Clicar de novo no mesmo lugar troca
     o tamanho: numa perna, o segundo clique junta a outra perna (calça inteira); depois vem a região
     maior. A IA é o MobileSAM (aberto, Apache 2.0): roda no seu computador, sem internet, e vem dentro
     do executável (+44 MB). Cada clique leva de 2 a 4 s em modelos de 1,5 milhão de faces.
   * **Apagar**: a área volta para a parte vizinha. **Desfazer/Refazer** (Ctrl+Z / Ctrl+Y) por pincelada.
   * **+ Nova cor** cria mais peças (vaso, chapéu, espada…); duplo clique no nome renomeia.
     **Sugerir de novo** descarta a pintura e reconhece outra vez.
3. **Separar peças** (Enter): o corte segue a fronteira entre as cores. Em cada ligação o programa faz
   um **corte plano só dentro da ligação** (o pescoço é cortado só no pescoço; o cabelo que desce ao
   lado continua inteiro na cabeça), e a face plana deixa o encaixe firme. Todas as peças saem fechadas
   e verificadas, com o nome e a cor da pintura. Um único Ctrl+Z desfaz tudo.
4. Em seguida abre a tela de encaixes, com todas as ligações na lista para você marcar quais
   recebem encaixe. Só aparecem sugestões de encaixe que passaram na validação.

![Peças separadas](docs/img/partes_separadas.png)

A pintura continua leve mesmo em modelos com milhões de triângulos: o modelo é dividido em blocos,
cada pincelada só atualiza os blocos que mudaram e a tela é redesenhada no máximo 40 vezes por segundo.

Quando a ligação não é plana (cabelo colado nos ombros e nas costas, pés afundados na base), o corte
segue **exatamente a sua pintura** nesse trecho, e as duas peças continuam encaixando uma na outra. Onde
dá, o corte continua plano (melhor para pino). Pontinhos soltos de uma cor, que sobram do pincel, voltam
para a cor em volta. Uma mancha pintada em cima da superfície (no meio do rosto, por exemplo) não vira
peça, e o programa avisa antes de separar. O **Corte por plano** continua disponível
para cortes retos.

### Separar pelas cores do arquivo

![Pintura pelas cores do arquivo](docs/img/cores_pintura.png)

Se o modelo veio **colorido**, as cores dele marcam onde cortar. Funciona com:

* **GLB/glTF e OBJ com textura** (como os personagens do Hunyuan3D);
* **PLY, GLB e OBJ com cor por vértice ou por face**;
* **3MF** com materiais/cores do padrão e **3MF pintado em multicor no Bambu Studio, OrcaSlicer ou
  PrusaSlicer** (cada filamento é uma cor, com a cor configurada no projeto).

Ao importar, as cores do arquivo aparecem nas peças (botão **Cores** na barra de visualização, atalho
**T**, liga e desliga). Ao abrir **Separar em partes** (K) numa peça colorida, a pintura inicial segue as cores do arquivo:

* **Cada bloco de cor vira uma parte.** Blocos da mesma cor que não se tocam são peças diferentes: se a
  pele do rosto e a pele das mãos estão separadas pela roupa, saem **Pele 1** (cabeça) e **Pele 2/3**
  (mãos), e não uma peça só. Os nomes vêm da cor (Pele, Azul, Amarelo…) e dá para renomear.
* **Sombras e ruído da textura** não viram cores novas: cores parecidas são juntadas
  ("Juntar cores parecidas", padrão 22; aumente se uma cor se dividiu em várias, diminua se duas cores se juntaram).
* **Manchas pequenas** (botões, olhos, sardas, até 0,5% da superfície) ficam com a cor em volta
  ("Ignorar manchas até"; use 0% para que cada detalhe vire peça).
* Em **Sugerir** dá para trocar para "Pela forma do personagem" (identificação normal) e voltar.
  **Aplicar** pinta de novo com as opções escolhidas.

Depois é o mesmo fluxo: confira, corrija com as ferramentas de pintura e **Separar peças** (Enter).
O corte segue a fronteira entre as cores, com tampas fechadas, e a tela de encaixes abre em seguida.
Quando a fronteira entre duas cores é quase reta (pescoço, cintura, punho) mas serrilhada pela textura,
o programa alinha a pintura a um plano: o corte sai **reto e liso**, bom para o encaixe. Fronteiras de
verdade tortas (cabelo sobre os ombros) seguem a pintura.
As cores ficam guardadas no projeto `.pm3d` e acompanham girar, escalar, corrigir e cortar.

![Peças separadas pelas cores](docs/img/cores_separado.png)

### Bases, totens e textos em relevo

![Base com texto e totem](docs/img/base_resultado.png)

* Clique em **Base / Totem** (atalho **B**). Funciona com ou sem modelo aberto.
* Formas: **retangular** (com cantos arredondados), **redonda**, **oval**, **polígono** (3 a 24 lados)
  e **totem** (placa em pé).
* **Inclinação das laterais** (pedestal: o topo fica menor que a sola), **chanfro do topo** com largura e
  ângulo escolhidos e, no totem, **inclinação para trás** com a sola sempre plana na mesa.
* **Textos** quantos quiser, cada um com: fonte (as instaladas no computador), altura das letras em mm,
  **relevo** (saliente) ou **gravado** (negativo) com a profundidade em mm, face (topo, frente, trás,
  esquerda, direita), posição, rotação, espaço entre letras, alinhamento e várias linhas. Acentos funcionam.
  Nas formas redondas e ovais o texto vai no topo.
* Com uma peça selecionada, a base já nasce **do tamanho da pegada do modelo, encostada embaixo dele**.
* **Posição**: mova a base para os lados e para frente/trás em relação ao boneco, gire-a em volta dele ou
  clique em **Centralizar**. A altura é automática (boneco apoiado na base) ou manual.
* **Encaixe do boneco**:
  * **Rebaixo com o formato dos pés**: a base é cavada com o contorno exato do que encosta nela, com a
    folga do perfil de material (PLA, PETG...) e a profundidade que você escolher.
  * **Pino em cada pé**: um pino sai da base no meio de cada pé e o pé recebe o furo com folga. O diâmetro é
    automático (o maior que deixa parede segura) ou escolhido por você. Pés pequenos demais são avisados.
  * O boneco translúcido na prévia mostra o rebaixo e os pinos. Editar a base refaz os furos; desligar os
    pinos devolve o boneco sem furos. Base e furos entram num único passo do Ctrl+Z.
* **Prévia em verde** no 3D, atualizada a cada ajuste ([captura](docs/img/base_previa.png)). Nada entra no projeto antes de **Criar**.
* Avisos de impressão em linguagem simples: letras com traço mais fino que 0,8 mm, letras menores que 3 mm,
  texto passando da borda da face, gravação que atravessaria a peça.
* A peça sai sempre **fechada** (Manifold3D). Selecione-a e clique de novo em Base / Totem para **editar**
  (as medidas e os textos ficam salvos no projeto). Mover a base mantém a edição; girar ou escalar a
  transforma numa malha comum.

## Baixar e usar no Windows 10/11 (sem instalar Python)

1. Abra a página de [versões para download](https://github.com/dragao6662011-crypto/partsmaker3d/releases/latest)
   e baixe **PartsMaker3D-Windows.zip** (cerca de 200 MB).
2. Clique com o botão direito no arquivo e escolha **Extrair tudo**.
3. Abra a pasta **PartsMaker3D** e dê dois cliques em **PartsMaker3D.exe**. Se o Windows mostrar
   "O Windows protegeu o computador", clique em **Mais informações** e depois **Executar assim mesmo**.

O executável é gerado automaticamente pelo GitHub a cada mudança (`.github/workflows/windows-exe.yml`,
receita em `packaging/partsmaker3d.spec`) e só é publicado se passar no autoteste
(`PartsMaker3D.exe --autoteste`, que importa, separa, corta e exporta um modelo de exemplo).

## Como executar pelo código-fonte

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
* `pecas_separadas.obj`: boneco com espada e base desconectadas;
* `funko_cabelo_base.stl`: estilo Funko com cabelo até os ombros, vaso na mão e base colada nos pés;
* `boneco_colorido.glb`: boneco colorido (pele, roupa azul, botas amarelas) para separar pelas cores.

## Atalhos

| Ação | Atalho |
|---|---|
| Novo / Abrir / Salvar | Ctrl+N / Ctrl+O / Ctrl+S |
| Importar / Exportar | Ctrl+I / Ctrl+E |
| Desfazer / Refazer | Ctrl+Z / Ctrl+Y |
| Analisar / Corrigir malha | Ctrl+M / Ctrl+R |
| Corte por plano / Cortar / Cancelar | C / Enter / Esc |
| Base / Totem | B |
| Separar em partes / Criar encaixes | K / J |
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
NumPy/SciPy/NetworkX/lxml (BSD-3), Manifold3D (Apache-2.0), fontTools (MIT).
Todas permitem distribuição comercial. PyMeshLab (GPL-3.0) foi evitado de propósito.
