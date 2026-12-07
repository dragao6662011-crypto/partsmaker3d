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
│       ├── base_panel.py     controles de bases, totens e textos
│       ├── dialogs.py        assistente de importação, correção, tamanho, exportação
│       ├── workers.py        tarefas em segundo plano
│       └── theme.py          tema escuro e ícones
├── assets/icons/             ícones SVG
├── assets/samples/           modelos de exemplo (gerados por tools/make_test_models.py)
├── tools/                    geração de modelos de teste e capturas de tela
├── tests/                    testes automatizados (pytest / pytest-qt)
└── docs/ARQUITETURA.md
```

Pastas previstas nas próximas etapas: `cutting/region_selection.py`, `connectors/` (Etapa 3),
`funko/` (Etapa 4), `assembly/` (Etapas 3-4).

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
| **2.5 Bases e textos** (feita) | Bases (retangular, redonda, oval, polígono) e totens com inclinação, chanfro e inclinação para trás; textos em relevo e gravados em qualquer face plana; prévia, avisos de impressão, edição posterior | Imprimir uma base com o nome do personagem |
| **3. Encaixes** | Pino cilíndrico/retangular/cônico, cavidade subtraída de verdade, perfis de tolerância (PLA/PETG calibráveis), posicionamento manual e automático. Base para o módulo de encaixes adaptativos (análise da superfície de contato, seleção automática do tipo) | Imprimir cabeça e corpo e montar |
| **4. Modo Funko** | Corte por seleção de regiões (pincel, expandir, reduzir, inverter), sugestão de cortes (pescoço, ombros, quadril) por regras geométricas (seções mais finas), planos coloridos que o usuário arrasta/gira/apaga, aprovação antes de cortar | Preparar um Funko completo |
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

## 9. Etapa 2.5: bases, totens e textos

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
