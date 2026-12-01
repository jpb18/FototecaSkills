---
name: photo-render
description: Aplica ajustes XMP já existentes e gera imagens sRGB em JPEG, TIFF ou PNG. Usa quando as fotografias já foram editadas e só falta renderizá-las.
---

# Aplicar os XMP existentes

Para editar e entregar uma sessão completa, usa `photo-export`.

1. Define `$SkillDir` como a pasta que contém este `SKILL.md`, `$Source` como a pasta das fotografias, `$Xmp` como a pasta dos XMP e `$Out` como a pasta de saída.
2. Corre em PowerShell. Acrescenta `--cull` com o caminho de `scores.json` se só quiseres renderizar a seleção de uma triagem existente.

```powershell
python (Join-Path $SkillDir 'scripts/run_pipeline.py') --source $Source --xmp $Xmp --output $Out --require-xmp --recursive
```

O comando grava JPEG sRGB por defeito e preserva os originais. `--require-xmp` omite imagens quando a pesquisa de XMP não encontra um sidecar. O esquema de pesquisa pode incluir XMP junto aos originais.

## Verificar o resultado

- Abre `$Out/summary.json`. Confirma `counts.ok`, `counts.skipped` e `counts.error`; o comando pode sair com `0` mesmo com imagens omitidas. Confere a existência dos ficheiros bem-sucedidos em `rendered/`.
- Se a pasta XMP indicada for a única fonte autorizada de ajustes, verifica também que `images[].xmp` aponta para ela antes de apresentar o resultado. Comunica omissões, campos em `unsupported_fields` e mudanças de renderizador que tenham afetado o trabalho.

Para formatos, ordem de pesquisa de XMP e suporte dos renderizadores, lê [references/renderizacao.md](references/renderizacao.md).
