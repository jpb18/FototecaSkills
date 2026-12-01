---
name: photo-compose
description: Endireita, reenquadra ou recorta uma seleção de fotografias e escreve a geometria em XMP. Usa para composição, proporções ou revisão de recortes.
---

# Corrigir o enquadramento

Para uma entrega completa com as opções por defeito, usa `photo-export`.

1. Define `$SkillDir` como a pasta que contém este `SKILL.md`, `$Source` como a pasta das fotografias, `$Scores` como o `scores.json` da mesma sessão e `$Out` como a pasta de saída. Se a triagem faltar, corre `photo-cull` primeiro.
2. Para composição sem intervenção, corre em PowerShell.

```powershell
python (Join-Path $SkillDir 'scripts/run_pipeline.py') compose --source $Source --cull $Scores --output $Out --automatic --recursive
```

`--automatic` conserva o enquadramento original em casos incertos. Para conservar também tom e cor de uma revelação já feita, acrescenta `--merged-develop` com o caminho da pasta XMP de `photo-develop`. O comando escreve os novos XMP em `$Out/xmp` ou, com essa opção, em `$Out/xmp-merged`. Os originais ficam na origem.

## Verificar o resultado

- Confirma saída `0` e `meta.errors: 0` em `$Out/compose-manifest.json`. Confere os XMP e usa `automatic_geometry: original_framing` para identificar propostas incertas preservadas no automático.
- Entrega `$Out/compose-report.html` e indica que foram gerados ajustes de composição. A renderização é uma etapa separada.

Para revisão pedida pelo utilizador, proporções, fusão de XMP ou encadear a entrega com opções de composição, lê [references/workflow.md](references/workflow.md). Se o pedido exigir julgamento visual explícito, lê também [references/semantics.md](references/semantics.md).
