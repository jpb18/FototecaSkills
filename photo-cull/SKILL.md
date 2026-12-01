---
name: photo-cull
description: Analisa a qualidade técnica, agrupa fotografias semelhantes e seleciona alternativas numa sessão. Usa quando o pedido é só triagem, seleção ou deteção de duplicados.
---

# Fazer a triagem

Para processar uma sessão até à entrega de imagens finais, usa `photo-export`.

1. Define `$SkillDir` como a pasta que contém este `SKILL.md`, `$Source` como a pasta das fotografias e `$Out` como a pasta do relatório.
2. Corre em PowerShell. Mantém a deteção de rostos por defeito.

```powershell
python (Join-Path $SkillDir 'scripts/run_pipeline.py') --source $Source --output $Out --recursive
```

O script lê JPG, JPEG e Sony ARW, agrupa capturas semelhantes e deixa os originais na origem. Usa `--no-faces` apenas se a deteção de rostos e olhos for dispensável para o pedido.

## Verificar o resultado

- Confirma saída `0` e a presença de `report.html`, `metadata.json` e `scores.json` em `$Out`.
- Conta as imagens analisadas em `metadata.json` (`total`). Para contar as que avançam, usa apenas registos de `scores.json` com `is_keeper: true` e categoria `KEEP` ou `REVIEW`. Um líder de grupo pode estar rejeitado.
- Entrega o link para `report.html` e indica quantas foram analisadas e selecionadas. Se o script falhar, comunica a causa indicada na saída.

Para interpretar métricas ou afinar limiares a pedido do utilizador, lê [references/triagem.md](references/triagem.md).
