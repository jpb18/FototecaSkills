# Seleção, formatos e compatibilidade

Usa `--recursive` quando a origem incluir subpastas. Ao usar uma triagem, passa `--cull` com o `scores.json`. Sem triagem, o script pesquisa os ficheiros compatíveis na origem.

## Pesquisa de XMP

1. Um ficheiro indicado por `--xmp` aplica-se a todas as imagens pedidas. Para ajustes próprios de cada fotografia, passa uma pasta.
2. Com uma pasta explícita, o script procura o XMP correspondente nessa pasta.
3. Sem correspondência, procura `photo-ai/xmp` nas localizações conhecidas e depois junto da origem.
4. Sem nenhum XMP, `--require-xmp` omite a imagem. Sem esse argumento, o motor renderiza a imagem sem ajustes XMP.

O resumo identifica o XMP usado por cada imagem. Usa o caminho `images[].xmp` para verificar a proveniência dos ajustes.

## Opções de saída

`--format jpeg|tiff|png` escolhe o formato. `--jpeg-quality N` tem efeito no JPEG e `--max-long-edge N` limita a dimensão maior sem ampliar. `--emit-xmp` grava cópias em `rendered-xmp/`. Usa `--sample N` apenas quando quiseres uma amostra.

## Motores e campos aplicados

- `--renderer auto` escolhe LightCraft quando disponível. `--renderer builtin` seleciona o motor integrado. `--renderer lightcraft` exige LightCraft instalado, com caminho opcional em `--lightcraft-cli`. O campo `images[].renderer` regista o motor que renderizou a imagem, incluindo a alternativa usada após falha do LightCraft.
- O motor integrado interpreta exposições, balanço de brancos, tom, cor global, curvas com pontos explícitos e geometria. Ambos os motores aplicam `fototeca:ChromaCleanup` antes de redimensionar.
- O LightCraft suporta também vários controlos de detalhe e redução de ruído do Camera Raw. Confere o suporte efetivo em `applied_fields` e `unsupported_fields`. Perfis de câmara, ajustes locais e máscaras podem ficar por aplicar.
- O render é uma aproximação. Usa uma amostra no editor de destino se for necessário comparar com Camera Raw ou Lightroom. A exportação incorpora sRGB e omite o EXIF da origem.

Para diagnosticar uma falha por fotografia, abre `logs/` ou as entradas de `images` em `summary.json`.
