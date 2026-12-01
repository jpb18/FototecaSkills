# Modos de execução e recuperação

Corre os exemplos em PowerShell depois de definir `$SkillDir` e `$Source` como no [ponto de entrada](../SKILL.md). Usa as cinco skills na mesma pasta-mãe. Se `OPENCODE_SKILLS_DIR` estiver definido, deve apontar para essa pasta-mãe. Para ver todos os argumentos, executa o script com `--help`.

## Pré-verificação e amostra

Usa `--dry-run` para ver o plano e os destinos sem escrever ficheiros. Para processar uma amostra sem misturar os resultados com a entrega normal:

```powershell
$Trial = Join-Path ([System.IO.Path]::GetTempPath()) ('fototeca-' + [guid]::NewGuid().ToString('N'))
python (Join-Path $SkillDir 'scripts/run_pipeline.py') --source $Source --recursive --sample 5 --work-dir (Join-Path $Trial 'work') --export-dir (Join-Path $Trial 'Export')
```

A triagem continua a analisar a origem. A revelação e as etapas seguintes usam até cinco imagens elegíveis, pela ordem da seleção.

## Confirmar os ficheiros sem abrir a galeria

Define `$Manifest` com o caminho indicado por `manifest` no JSON final. Este comando devolve só o estado, a contagem e os caminhos em falta.

```powershell
$Result = Get-Content -LiteralPath $Manifest -Raw | ConvertFrom-Json
$Files = @($Result.exported_images)
$Missing = @($Files | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) })
[pscustomobject]@{ Status = $Result.status; Complete = $Result.full_pipeline_claim; Exported = $Files.Count; Missing = $Missing }
```

## Entregar noutro destino

- Usa `--export-dir` com uma pasta nova para criar uma entrega limpa. Numa pasta existente, o comportamento por defeito conserva os ficheiros e acrescenta sufixos a nomes repetidos. Aplica `--overwrite-export` apenas se o utilizador pedir substituição.
- Usa `--work-dir` para guardar os intermédios noutro local, fora da origem e do destino de entrega.
- `--format jpeg|tiff|png`, `--max-long-edge N` e `--jpeg-quality N` controlam a saída. Por defeito, JPEG sRGB com qualidade 92 e resolução integral. Acrescenta `--emit-xmp` quando também forem pedidos os sidecars.
- `--renderer auto` usa LightCraft se estiver disponível, ou o motor integrado. Escolhe `--renderer builtin` se for necessário usar exclusivamente o motor integrado. Usa `--renderer lightcraft --lightcraft-cli CAMINHO` se for pedido um executável específico.

## Reutilizar resultados da mesma sessão

| Objetivo | Argumentos |
| --- | --- |
| Reutilizar a triagem guardada na pasta de trabalho | `--reuse-cull`. Mantém a mesma origem e a mesma pasta de trabalho. |
| Usar uma triagem existente noutro local | `--cull CAMINHO`, apontando para a pasta ou para o JSON da triagem. |
| Renderizar e entregar usando XMP existentes | `--cull CAMINHO --no-develop --xmp PASTA`. O fluxo usa os XMP indicados como fonte preferida. Consulta a precedência em `photo-render` se faltar algum. |
| Copiar renders existentes | `--reuse-cull --no-develop --no-render` com a mesma pasta de trabalho. Confirma que o manifesto de renderização pertence à sessão atual. |

Usa `--no-compose` se o utilizador pedir edição sem reenquadramento. O fluxo integral usa o perfil neutro fornecido nesta skill. Para pedir opções específicas de recorte, usa o subcomando `pipeline` descrito em `photo-compose`.

## Localizar a causa de uma falha

1. Lê o erro da etapa indicada e o JSON final, se existir. O valor `manifest` da saída permite distinguir o manifesto atual de um anterior.
2. Inspeciona apenas o relatório da etapa relevante, dentro da pasta de trabalho.

| Etapa | Ficheiro principal |
| --- | --- |
| Triagem | `pre-cull-report/scores.json` |
| Revelação | `photo-ai/metadata.json` |
| Composição | `photo-compose/compose-manifest.json` |
| Renderização | `photo-render/summary.json` |

3. Corrige um problema identificável, como origem errada, dependência em falta ou pasta sem permissão. Conserva a causa original se o problema persistir. Um lote sem imagens elegíveis deve ser comunicado como tal. As etapas omitidas, os erros e os campos XMP ignorados fazem parte do resultado.
