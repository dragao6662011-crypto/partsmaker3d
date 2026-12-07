# PartsMaker 3D: análise, arquitetura e plano

Este documento responde à seção 19 da especificação: análise das tecnologias,
dificuldades técnicas, arquitetura definitiva, estrutura de diretórios,
dependências e plano de implementação por etapas.

## 1. Fluxo do produto

```
IMPORTAR → ANALISAR/CORRIGIR → IDENTIFICAR PARTES → SEPARAR → CRIAR ENCAIXES → VALIDAR → EXPORTAR STL
   (Etapa 1)   (Etapa 1)           (Etapas 4-5)      (Etapa 2)     (Etapa 3)       (todas)   (Etapa 1)
```

Decisão combinada com o usuário: **a análise e a correção de malha rodam na
importação**, e não só na exportação. Cortes (Etapa 2) e encaixes (Etapa 3)
dependem de uma malha fechada; corrigir só no fim faria as etapas do meio
falharem. Na exportação existe uma **checagem final rápida** que corrige ou
avisa em linguagem simples.

Ao importar, o usuário vê um único assistente:

* "Encontramos N problemas. Corrigir automaticamente?" com a lista em linguagem simples;
* unidade do arquivo e opção de ajustar a altura (proporção sempre mantida);
* opção de deixar em pé (GLB/glTF usam Y para cima; fatiadores usam Z).

Tudo é feito numa cópia. O arquivo original fica guardado dentro do projeto,
e qualquer passo pode ser desfeito.

## 2. Avaliação das tecnologias propostas

| Tecnologia | Decisão | Motivo |
|---|---|---|
| Python 3.11 | **Usar** | Todas as bibliotecas escolhidas têm wheels para Windows 10/11 em 3.11. |
| PySide6 | **Usar** | Qt oficial, LGPL-3.0 (permite distribuir software fechado com link dinâmico). |
| VTK + PyVista + pyvistaqt | **Usar** | Visualizador 3D maduro, BSD/MIT, integra direto num widget Qt. |
| trimesh | **Usar (núcleo)** | Leitura/escrita STL/OBJ/GLB/glTF/PLY/3MF, análise topológica, MIT. |
| NumPy / SciPy / NetworkX | **Usar** | Base do cálculo; SciPy e NetworkX são usados pelo trimesh para grafos. |
| Manifold3D | **Usar (cortes e encaixes)** | Corte por plano e booleanas robustos e garantidamente fechados, em float64 (Apache-2.0). |
| PyMeshLab | **Não usar por padrão** | Licença GPL-3.0: obrigaria o programa inteiro a ser GPL ao distribuir. Pode virar plugin opcional para reparos pesados. |
| Open3D | **Não usar** | Pacote pesado (~400 MB) e redundante com trimesh/VTK para o que precisamos. |
| Blender Python API | **Não usar** | Exigiria o Blender instalado e é GPL. Só como último recurso, fora do processo. |

## 3. Dificuldades técnicas identificadas

1. **Modelos de IA (Hunyuan3D) vêm sem unidade e com Y para cima.** Um GLB típico
   mede ~2 unidades. Interpretado em mm, vira um boneco de 2 mm. Solução: o
   assistente detecta e sugere ajustar a altura; nunca escala sozinho.
2. **Costuras de UV parecem buracos.** GLB/OBJ duplicam vértices nas costuras de
   textura. Vértices na mesma posição são unidos na leitura (não altera a forma).
3. **Malhas abertas, não-manifold, faces duplicadas e normais invertidas** são
   comuns em malhas geradas por IA. A correção fecha buracos pequenos, remove
   faces sem área/duplicadas e torna as normais consistentes. Buracos grandes
   (acima de um limite configurável) não são fechados às cegas: são relatados.
4. **Separar regiões conectadas (cabeça/corpo)** exige corte com tampa fechada.
   O corte por plano do trimesh falha em malhas imperfeitas; por isso a Etapa 2
   usará Manifold3D, que garante resultado fechado.
5. **Encaixes reais** exigem booleanas confiáveis entre malhas fechadas. Mesma
   base (Manifold3D) da Etapa 2, com validação depois de cada operação.
6. **Desempenho:** modelos de 500 mil a 1 milhão de faces. Operações pesadas
   rodam em segundo plano; as malhas são imutáveis e compartilhadas entre
   estados do histórico para não duplicar memória.
7. **Seleção por hardware do VTK** falha em alguns drivers (visto no Linux sem
   GPU). A seleção de peças usa picking por raio (software).

## 4. Arquitetura

Três camadas, sem dependência da interface nas camadas de baixo:

```
interface/  (PySide6 + PyVista)   janelas, painéis, diálogos, viewport, tarefas em 2º plano
   │ chama
project/    (sem Qt)              Document, histórico (desfazer/refazer), operações, salvar/abrir
   │ usa
core/ + cutting/ (sem Qt)         importação, análise, correção, exportação, unidades, transformações
```

Princípios:

* **Malhas imutáveis.** Uma `Part` nunca tem a malha alterada no lugar; cada
  operação gera uma malha nova. O histórico guarda estados (`DocState`) que
  compartilham as malhas inalteradas: desfazer/refazer é barato e o original
  nunca é destruído.
* **Operações testáveis.** Toda operação (`project/operations.py`) funciona sem
  interface; a janela só as chama. Os testes cobrem cada uma.
* **Sem simulação.** Nenhum botão finge funcionar. Ferramentas das próximas
  etapas aparecem desativadas, com a etapa no tooltip.
* **Unidade interna única: milímetros.** A unidade de exibição é só visual.

## 5. Estrutura de diretórios

```
partsmaker3d/                 (raiz do repositório)
├── main.py                   ponto de entrada
├── executar.bat              Windows: cria o ambiente e abre o programa
├── requirements.txt / requirements-dev.txt / pyproject.toml
├── partsmaker3d/
│   ├── app.py                cria QApplication, tema, logs
│   ├── logging_setup.py      logs rotativos em %APPDATA%\PartsMaker3D\logs
│   ├── core/
│   │   ├── units.py          mm/cm/m, formatação pt-BR
│   │   ├── part.py           Part, DocState, OriginalModel
│   │   ├── mesh_import.py    STL/OBJ/GLB/glTF/PLY/3MF, orientação e escala
│   │   ├── mesh_validation.py análise: buracos, não-manifold, normais...
│   │   ├── mesh_repair.py    correção numa cópia, relatório antes/depois
│   │   ├── mesh_export.py    checagem final, STL/3MF/OBJ, estrutura de pastas
│   │   └── transform.py      escala uniforme, rotação, Y→Z
│   ├── cutting/
│   │   ├── component_detection.py  componentes desconectados
│   │   └── plane_cut.py      corte por plano (Manifold3D), validação, seção do corte
│   ├── segmentation/
│   │   ├── labels.py         partes pintadas (uma por face)
│   │   ├── auto.py           identificação automática do personagem
│   │   ├── slab.py           corte plano só dentro da ligação
│   │   ├── label_cut.py      corte seguindo as cores
│   │   └── brush.py          ferramentas de pintura
│   ├── connectors/
│   │   ├── tolerance.py      perfis de tolerância por material
│   │   ├── contact.py        análise da superfície de contato (FASE 1)
│   │   ├── suggest.py        sugestão de tipo, tamanho e posição (FASE 2)
│   │   ├── shapes.py         sólidos de pino, cavidade e ímã
│   │   ├── builder.py        booleanas e validação (FASES 3 e 4)
│   │   └── calibration.py    peça de calibração de folgas
│   ├── bases/
│   │   ├── fonts.py          fontes do sistema, contorno das letras (fontTools)
│   │   └── base_builder.py   bases/totens (Manifold3D), textos em relevo/gravados, avisos
│   ├── project/
│   │   ├── document.py       documento aberto
│   │   ├── history_manager.py desfazer/refazer
│   │   ├── operations.py     operações sobre o documento
│   │   └── project_manager.py salvar/abrir .pm3d
│   └── interface/
│       ├── main_window.py    janela, menus, barras, fluxo
│       ├── viewport.py       visualizador 3D
│       ├── panels.py         ferramentas, peças, malha, histórico
│       ├── cut_panel.py      controles do corte por plano
│       ├── connector_panel.py tela de encaixes
│       ├── segment_panel.py  tela de separar em partes
│       ├── base_panel.py     tela de bases, totens e textos
│       ├── dialogs.py        assistente de importação, correção, tamanho, exportação
│       ├── workers.py        tarefas em segundo plano
│       └── theme.py          tema escuro e ícones
├── assets/icons/             ícones SVG
├── assets/samples/           modelos de exemplo (gerados por tools/make_test_models.py)
├── tools/                    geração de modelos de teste e capturas de tela
├── tests/                    testes automatizados (pytest / pytest-qt)
└── docs/ARQUITETURA.md
```


## 6. Formato de projeto (.pm3d)

ZIP com `projeto.json` (peças, cores, visibilidade, unidades, histórico de
operações, cortes, encaixes, tolerâncias), `original/<arquivo>` (cópia exata
do arquivo importado), `malhas/<id>.npz` (cada peça em float64, sem perda) e
`original_malhas/<id>.npz`. A gravação é atômica (arquivo temporário + troca).

A exportação cria:

```
Projeto_Funko/
  Original/personagem_original.glb
  Pecas/cabeca.stl, corpo.stl, ...
  Projeto/projeto_parts.json
```

## 7. Plano por etapas

| Etapa | Conteúdo | Critério de conclusão |
|---|---|---|
| **1. Fundação** (feita) | Interface, visualizador, importação STL/OBJ/GLB/glTF/PLY/3MF, dimensões e escala, análise e correção na importação, salvar/abrir projeto, exportação com checagem final, componentes desconectados, desfazer/refazer | Importar um personagem real e visualizá-lo corretamente |
| **2. Cortes** (feita) | Plano de corte interativo (mover, girar, inclinar, inverter, prévia), corte nos 3 eixos e inclinado com Manifold3D, tampas fechadas, validação das duas peças | Cortar a cabeça e obter duas malhas independentes e válidas |
| **3. Encaixes** (feita) | Pino cilíndrico/retangular/cônico, cavidade subtraída de verdade, perfis de tolerância (PLA/PETG calibráveis), posicionamento manual e automático. Base para o módulo de encaixes adaptativos (análise da superfície de contato, seleção automática do tipo) | Imprimir cabeça e corpo e montar |
| **4. Separar em partes** (feita) | Pintura das partes com identificação automática e pincel (pincel, inteligente, balde, retângulo, laço, apagar), corte local seguindo as cores. Identificação de cabeça, tronco, braços, pernas e base por regras geométricas, aprovação antes de cortar | Preparar um Funko completo |
| **Bases e textos** (feita, 0.4.1) | Bases (retangular, redonda, oval, polígono) e totens com inclinação, chanfro e inclinação para trás; textos em relevo e gravados em qualquer face plana; prévia, avisos de impressão, edição posterior | Imprimir uma base com o nome do personagem |
| **5. Automação** | Reconhecimento assistido, sugestões inteligentes; IA opcional e sempre com aprovação | - |
| **6. Finalização** | Reparos avançados, exportação em lote, desempenho, instalador Windows (PyInstaller) | - |

## 8. Etapa 2: como o corte funciona

1. O painel gera um plano a partir de eixo base, posição (mm) e duas inclinações
   (`plane_from_controls`). Arrastar o plano no 3D faz o caminho inverso
   (`controls_from_plane`), então painel e 3D ficam sempre sincronizados.
2. A prévia usa um recorte rápido só para exibição (VTK), sem tocar no projeto.
3. Ao confirmar, a peça é convertida para Manifold3D em float64 e dividida com
   `split_by_plane`, que fecha as duas superfícies de corte.
4. `validate_cut` confere separação, tampas fechadas, soma dos volumes (tolerância 0,1%)
   e escala. Só então `apply_cut` troca a peça pelas duas metades, num único passo do histórico,
   e grava o plano em `cortes` no projeto.
5. Malha aberta não é cortada: o usuário é convidado a corrigir antes (corrigir e cortar em um clique).
6. Se o plano passa por mais de uma região (por exemplo, pescoço e braços), a parte fica com
   pedaços soltos e o programa avisa; "Separar componentes" transforma cada pedaço em peça.

## 9. Etapa 3: como os encaixes funcionam

Encaixes são **modificadores não destrutivos**. Cada corte cria uma *junta*
(`{"id", "a", "b", "plano", "encaixe"}`) no `DocState`. Quando uma junta recebe
encaixes, as duas peças guardam a `base_mesh` (a peça como saiu do corte) e a malha
final é sempre recalculada como `base ∪ pinos − cavidades` de todas as juntas da peça.
Por isso trocar o tipo não exige refazer o corte, e remover devolve a peça exata.

Módulos (`partsmaker3d/connectors/`):

* `tolerance.py`: perfis (PLA, PETG, ABS/ASA, TPU, Resina + perfis do usuário em
  `%APPDATA%/PartsMaker3D/perfis_tolerancia.json`).
* `contact.py` (FASE 1): fatia as duas peças a ±0,02 mm do plano com `Manifold.slice`,
  intersecta as seções (só o que encosta dos dois lados), separa em regiões e mede área,
  maior círculo inscrito (busca binária com `offset`), eixos principais, convexidade e
  inclinação. `depth_available` mede a profundidade útil dentro de cada peça.
* `suggest.py` (FASE 2): escolhe tipo, tamanho e posição pelas regras do módulo adaptativo
  (cabe com folga + parede mínima, antirrotação em contato redondo, um encaixe por região,
  sem pressão em material flexível). Se nada cabe, devolve uma explicação e nenhuma sugestão.
* `shapes.py`: sólidos no referencial local da junta (plano em z = 0, +z para a peça "a"):
  pino cilíndrico com chanfro, cônico, com chave (lado chato), retangular e bolsos para ímã;
  a cavidade é o mesmo sólido crescido pela folga radial e de fundo.
* `builder.py` (FASES 3 e 4): faz as booleanas com Manifold3D e valida (pino na peça certa,
  cavidade subtraída, sem interferência, folga, superfície externa e parede mínima,
  colisão entre encaixes, direção de montagem, peças fechadas). `apply_connectors` só aceita
  um resultado aprovado.
* `calibration.py`: peça de calibração de folgas.

**Várias ligações de uma vez**: a tela lista todas as juntas com caixinhas. `ops.build_many` gera
e valida as marcadas em sequência, e cada uma aprovada entra no estado antes da próxima (o corpo
recebe encaixes do pescoço, dos ombros e das pernas). `ops.apply_many` aplica o estado final num
único passo do histórico. As análises de contato de cada junta ficam em cache enquanto as malhas
não mudam.

Transformações rígidas das duas peças movem junto o plano da junta. Escala e reparo
"assam" os encaixes na malha e removem a junta, porque a folga não pode ser escalada.

Vistas: **explodida** desloca só os atores do VTK a partir do centro da cena;
**em corte** corta cada peça com `trim_by_plane` apenas para desenhar (com tampa),
de frente para a câmera e passando pelo centro da junta na tela de encaixes.

## 10. Etapa 4: separar em partes pintando

Fluxo: identificação automática → pintura (uma cor por parte) → o usuário corrige com o
pincel → corte seguindo as cores. Módulos em `partsmaker3d/segmentation/`:

* `labels.py`: `Segmentation` (um número de parte por face + nomes e cores). `paint_mesh` divide
  triângulos compridos (sem mudar a forma, volume idêntico) para a pintura ter detalhe.
* `slab.py`: **corte local**. Em vez de um plano infinito, cada ligação é cortada por uma lâmina
  plana de 0,02 mm que cobre só a região da seção daquela ligação (`Manifold.slice` no plano,
  `decompose`, escolhe a região). O cabelo que cruza o mesmo plano não é tocado. As duas faces
  ficam planas, então os encaixes da Etapa 3 funcionam sem mudança.
* `auto.py`: identificação por geometria (sem IA). Base: fatias de baixo bem mais largas que os pés.
  Pescoço: menor seção central entre cabeça e tronco. Pernas: duas regiões centrais até a virilha,
  uma lâmina por perna. Ombros: varredura lateral na faixa do tronco (só a parte ligada ao tronco,
  então mechas de cabelo soltas não atrapalham). Corta com as lâminas, dá nome aos pedaços pelo lado
  de cada lâmina e pinta cada face com o pedaço mais próximo. Os planos usados viram "dicas".
* `label_cut.py`: para cada fronteira entre duas cores, ajusta um plano ao contorno (PCA; usa a dica
  automática quando coincide), pega na seção as regiões que o contorno envolve e corta com a lâmina.
  Cada pedaço vai para a cor que mais aparece nele (as tampas do corte não votam). Fronteiras que
  não envolvem uma ligação (mancha pintada na superfície) são ignoradas com aviso; partes que
  continuam ligadas por outro ponto também geram aviso, e o usuário decide se separa assim mesmo.
* `brush.py` / **Contorno** (`Painter.plane_ring` e `fill_planes`): corte reto. Por padrão a direção
  vem da tela (`MainWindow._contour_axis`: horizontal = normal Z; vertical = direita da câmera; a
  inclinação gira essa normal em torno da direção da visão) e `plane_ring(..., fixed=True)` só fatia.
  Se um vértice cai exatamente no plano, o plano é deslocado um fio para o anel não quebrar.
  No modo Automática: (1) a direção da parte
  no ponto é a do corte plano fechado mais curto que passa por ele (3 a 7 palpites a partir das normais
  em volta do ponto, perpendiculares à normal da superfície ali, refinados pelas normais do próprio
  corte). (2) O anel é só o componente das faces cortadas pelo plano que contém o ponto (não o modelo
  todo), e a linha é reta dentro de cada triângulo. (3) Para uma direção fixa, a projeção mín./máx. de
  cada face no eixo fica guardada: ao deslizar o mouse, cada anel sai em ~4 ms num modelo de 900 mil
  triângulos. A região pintada é o pedaço limitado pelos anéis; cada corte vira uma "dica" (`seg.hints`)
  e a separação corta exatamente nesse plano. Na tela: no máximo um cálculo a cada 40 ms, sempre o pedido
  mais recente, em segundo plano; o clique usa o anel já mostrado. `tools/medir_contorno.py` mede tudo
  isso num computador (incluindo o tempo de desenho da tela).
* `surface_cut.py`: **corte pela pintura**, para fronteiras que não são um anel plano (cabelo colado
  no corpo). Depois das lâminas, cada pedaço que ainda mistura cores é aberto ao longo da fronteira
  pintada; cada abertura vira um ciclo de arestas, fechado com uma tampa (triangulação do contorno
  projetado no plano médio com `manifold3d.triangulate`, ou leque a partir do centro se a projeção se
  cruza). A tampa é calculada uma vez por abertura e usada invertida no outro lado, então as peças
  ficam fechadas e com a mesma face de contato. Um pedaço cuja área pintada é menor que 1,6× a área
  da tampa é uma mancha na superfície e volta para a cor vizinha. Antes de cortar, `clean_specks`
  devolve pontinhos soltos (menos de 5% do maior pedaço da mesma cor) para a cor em volta.
* `brush.py`: pincel (bola ao redor do ponto, só faces ligadas ao ponto clicado), pincel
  inteligente (não cruza arestas com dobra maior que o limite), balde (componente conectado da
  mesma cor até as dobras), retângulo e laço (faces viradas para a câmera dentro do polígono na
  tela), apagar (as faces recebem a parte vizinha) e desfazer/refazer por pincelada.

Na tela, o visualizador troca o estilo de interação: botão esquerdo usa a ferramenta, o direito
gira. O ponto clicado vem de um `vtkCellPicker` com `vtkStaticCellLocator` (rápido em malhas grandes)
e as cores são um array por face atualizado só onde mudou.

Desempenho da pintura (causa do travamento da primeira versão: a cada movimento do mouse a malha
inteira era reenviada à placa de vídeo, a tela redesenhada e o cursor recriado):

* a malha é dividida em blocos espaciais de até 40 mil faces, um ator e um localizador por bloco;
  uma pincelada só reenvia as cores dos blocos tocados;
* os movimentos do mouse são juntados por um temporizador de 25 ms (no máximo um desenho por tique);
* o cursor é criado uma vez e só é movido;
* o `Painter` (vizinhança, ângulos das dobras, árvore KD) é montado em segundo plano;
* pinceladas rápidas são interpoladas ao longo do caminho para não deixar falhas (um só cálculo
  para o caminho inteiro, `Painter.brush_path`);
* o estilo de pintura é instalado via `plotter.iren.style` (não direto no VTK): o PyVista reaplica o
  estilo registrado nele a cada duplo clique, e antes isso trocava o pincel pela rotação comum.

`ops.apply_split` troca a peça pelas novas num único passo do histórico e cria uma junta por ligação.
As sugestões de encaixe passam por `ops.suggest_connectors`, que gera e valida cada opção e
descarta as que enfraqueceriam a peça.

## 11. Bases, totens e textos

1. `BaseSpec` descreve a forma (contorno, medidas, inclinação, chanfro, inclinação do totem) e uma
   lista de `TextSpec`. Tudo em mm.
2. O sólido é o fecho convexo de três contornos empilhados (sola, início do chanfro, topo), cada um
   obtido com `offset` do contorno da sola. Como todas as formas são convexas, isso dá faces retas e
   exatas sem booleanas. O totem é inclinado com um cisalhamento (a sola continua em z = 0).
3. As letras são lidas do arquivo da fonte com o fontTools (curvas divididas em segmentos, glifos
   compostos decompostos, regra de preenchimento não-zero) e viram um `CrossSection`.
4. Para cada texto é escolhida a face plana do sólido mais alinhada com a direção pedida; o texto é
   extrudado ao longo da normal dessa face e somado (relevo, entrando 0,3 mm na base) ou subtraído
   (gravado). Funciona também nas faces inclinadas.
5. Avisos: abertura morfológica de 0,4 mm detecta traços finos; o contorno da face detecta texto
   fora da borda; a espessura ao longo da normal impede gravação que atravesse a peça.
6. A peça guarda seus parâmetros (`Part.params`), salvos no `.pm3d`, para ser editada depois.
7. **Encaixe do boneco** (`_fit_figure`): a parte da peça abaixo do topo da base é projetada em XY
   (`Manifold.project`), aumentada pela folga do perfil de tolerância e subtraída da base (rebaixo).
   Os pinos ficam no centro do maior círculo que cabe em cada pé (contato de 1 mm), com diâmetro
   automático respeitando a parede mínima do perfil; o furo no pé só é aceito se ficar inteiro dentro dele.
   A malha do boneco sem furos fica em `Part.fit_source` (salva no projeto), então editar a base
   refaz os furos do zero e desligar os pinos devolve o boneco original.
