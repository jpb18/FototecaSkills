# Afinação e perfis

Para ver todos os argumentos, corre `scripts/run_pipeline.py --help` com Python.

| Pedido | Opção |
| --- | --- |
| Revelar só as primeiras N imagens elegíveis | `--sample N`. Entrega uma amostra. |
| Gerar XMP e relatório sem pré-visualizações | `--no-previews`. |
| Usar o motor integrado | `--no-lightcraft`. Mantém o mesmo motor na renderização final. |
| Usar um executável LightCraft específico | `--lightcraft-cli CAMINHO`. |
| Selecionar um perfil existente | `--profile CAMINHO`. O modo integral de `photo-export` fornece o seu próprio perfil neutro. |
| Recalcular resultados na mesma pasta | `--force`. Usa quando for necessário invalidar o trabalho existente. |
| Ajustar ligeiramente o balanço de brancos | `--wb-trim`, com base em regiões neutras detetadas. |
| Evitar ajustes por agrupamento de luz | `--no-scene-grouping`. |
| Desativar a correção medida no preview | `--no-refine`. |
| Usar descodificação local em vez do render LightCraft para calibrar | `--fast`, com aproximação do resultado. |

Os XMP são calibrados com base no motor selecionado e nas referências disponíveis. A revelação pode usar uma fotografia semelhante para levantar sombras e meios-tons, e regista a decisão em `develop.rationale`. O campo `fototeca:ChromaCleanup` é interpretado pelo renderizador da Fototeca. Os editores externos podem ignorá-lo.

## Preferências pedidas pelo utilizador

O perfil predefinido do comando autónomo de revelação é `~/.config/opencode/photo-develop/style-profile.json`, criado se faltar. Para atualizar preferências explicitamente aprovadas, usa `scripts/update_preferences.py --feedback CAMINHO --profile CAMINHO` com Python. O formato consta de [feedback-template.json](feedback-template.json). O programa aprende a diferença entre ajustes sugeridos e aprovados.

O parâmetro `--adjacent-sidecars` copia novos XMP para junto das capturas. Usa-o apenas se o destino pedido for a pasta de origem. Os sidecars adjacentes existentes são preservados.

Para contexto técnico sobre o motor, consulta [a investigação da revelação](../docs/afinar-revelacao-investigacao.md).
