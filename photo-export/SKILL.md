---
name: photo-export
description: Corre a pipeline fotográfica completa e entrega imagens finais. Usa para editar, processar ou exportar uma sessão de fotografias do início ao fim.
---

# Processar e entregar uma sessão

1. Confirma a pasta de origem. Usa a pasta já identificada na conversa quando for inequívoca.
2. Define `$SkillDir` como a pasta que contém este `SKILL.md` e `$Source` como o caminho absoluto da sessão. Corre este comando em PowerShell e aguarda pelo código de saída.

```powershell
python (Join-Path $SkillDir 'scripts/run_pipeline.py') --source $Source --recursive
```

O comando executa triagem, revelação, composição, renderização e cópia. Aceita JPG, JPEG e Sony ARW. A entrega por defeito usa `<origem>/Export` e o trabalho fica na pasta irmã `<origem>.photo-export-work`. Os originais são preservados. Os relatórios são resultados para inspeção, e o fluxo automático prossegue sem revisão manual.

## Verificar a entrega

Usa o JSON final do comando. Abre o caminho indicado por `manifest`, porque o ficheiro pode chamar-se `export-summary-2.json` numa repetição.

| Resultado | Como responder |
| --- | --- |
| Saída `0`, `status: ok`, `full_pipeline_claim: true` | Confirma que os ficheiros em `exported_images` existem. Indica o número entregue, a pasta e as etapas reutilizadas, se aplicável. |
| `status: sample` | Confirma os ficheiros em `exported_images` e indica que é uma amostra. |
| `status: dry-run` | Apresenta o plano. Este modo não cria uma entrega. |
| `status: no_op` | Indica que não houve nova entrega. |
| Saída diferente de `0` ou `status: partial/error` | Identifica a etapa que falhou pelo erro ou pelo resumo. Indica quantos ficheiros foram entregues, se houver. |
| `status: ok` e `full_pipeline_claim: false` | Explica o que foi feito a partir de `stages`. O manifesto indica as etapas reutilizadas ou omitidas. |

Para amostras isoladas, reutilização de resultados, configuração do destino ou recuperação de erros, lê [references/operacoes.md](references/operacoes.md). Para os critérios de edição de um profissional e a consistência entre fotografias, lê [references/fluxo-profissional.md](references/fluxo-profissional.md).
