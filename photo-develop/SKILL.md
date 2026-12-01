---
name: photo-develop
description: Revela uma seleção de fotografias, cria ajustes de tom e cor em XMP e gera pré-visualizações. Usa para revelação ou ajustes de exposição, brancos e ruído, sem exportar uma galeria.
---

# Revelar uma seleção

Para editar e entregar a sessão completa, usa `photo-export`.

1. Define `$SkillDir` como a pasta que contém este `SKILL.md` e `$Source` como a pasta das fotografias. Usa o `scores.json` de triagem da mesma sessão em `$Scores`. Se faltar, corre `photo-cull` primeiro.
2. Define `$Out` como a pasta de saída e corre em PowerShell.

```powershell
python (Join-Path $SkillDir 'scripts/run_pipeline.py') --source $Source --cull $Scores --output $Out
```

O script usa os ARW quando disponíveis e gera ajustes neutros para JPEG isolado. Os XMP ficam em `$Out/xmp`. Usa a composição se for preciso recortar ou endireitar; usa `photo-render` se só for preciso aplicar os XMP aos píxeis.

## Verificar o resultado

- Abre `$Out/metadata.json`. Confirma a saída `0`, `errors` vazio e a existência dos XMP atuais listados em `$Out/scores.json` nos campos `develop.xmp`. Confere que há XMP para a seleção esperada. `processed_this_run` pode ser zero ao reutilizar o trabalho.
- Entrega o caminho de `xmp/` e do `report.html`. As pré-visualizações, quando geradas, ficam em `previews/`. Se faltarem resultados, indica a diferença ou o erro.

Para amostras, perfis, afinação e compatibilidade de renderizadores, lê [references/revelacao.md](references/revelacao.md).
