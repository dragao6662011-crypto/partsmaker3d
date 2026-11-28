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
| Manifold3D | **Etapa 2** | Booleanas e corte por plano robustos e garantidamente fechados (Apache-2.0). Hoje só gera os modelos de teste. |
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
│   │   └── component_detection.py  componentes desconectados
│   ├── project/
│   │   ├── document.py       documento aberto
│   │   ├── history_manager.py desfazer/refazer
│   │   ├── operations.py     operações sobre o documento
│   │   └── project_manager.py salvar/abrir .pm3d
│   └── interface/
│       ├── main_window.py    janela, menus, barras, fluxo
│       ├── viewport.py       visualizador 3D
│       ├── panels.py         ferramentas, peças, malha, histórico
│       ├── dialogs.py        assistente de importação, correção, tamanho, exportação
│       ├── workers.py        tarefas em segundo plano
│       └── theme.py          tema escuro e ícones
├── assets/icons/             ícones SVG
├── assets/samples/           modelos de exemplo (gerados por tools/make_test_models.py)
├── tools/                    geração de modelos de teste e capturas de tela
├── tests/                    testes automatizados (pytest / pytest-qt)
└── docs/ARQUITETURA.md
```

Pastas previstas nas próximas etapas: `cutting/plane_cut.py`,
`cutting/region_selection.py` (Etapa 2), `connectors/` (Etapa 3),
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
| **2. Cortes** | Plano de corte interativo (mover, girar, inclinar, inverter, prévia), corte nos 3 eixos e inclinado com Manifold3D, tampas fechadas, validação das duas peças | Cortar a cabeça e obter duas malhas independentes e válidas |
| **3. Encaixes** | Pino cilíndrico/retangular/cônico, cavidade subtraída de verdade, perfis de tolerância (PLA/PETG calibráveis), posicionamento manual e automático. Base para o módulo de encaixes adaptativos (análise da superfície de contato, seleção automática do tipo) | Imprimir cabeça e corpo e montar |
| **4. Modo Funko** | Sugestão de cortes (pescoço, ombros, quadril) por regras geométricas (seções mais finas), planos coloridos que o usuário arrasta/gira/apaga, aprovação antes de cortar | Preparar um Funko completo |
| **5. Automação** | Reconhecimento assistido, sugestões inteligentes; IA opcional e sempre com aprovação | - |
| **6. Finalização** | Reparos avançados, exportação em lote, desempenho, instalador Windows (PyInstaller) | - |
