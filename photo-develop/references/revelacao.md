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
| Manter o balanço de brancos da câmara em cada fotografia | `--no-scene-wb`. Por defeito, cada grupo de luz recebe um balanço de brancos absoluto comum. |
| Ajustar ligeiramente o balanço de brancos | `--wb-trim`, com base em regiões neutras detetadas. Só é aplicado sobre o balanço de brancos do grupo. |
| Evitar a sincronização da exposição, cor e curva por grupo de luz | `--no-scene-grouping`. |
| Desativar a correção medida no preview | `--no-refine`. |
| Usar descodificação local em vez do render LightCraft para calibrar | `--fast`, com aproximação do resultado. |

## Consistência da sessão

Com o LightCraft disponível, a revelação agrupa as fotografias por luz: em ordem de captura, separa-as quando há uma pausa de mais de 10 minutos e quando a exposição captada (tempo, abertura e ISO) difere mais de 1 EV. Cada grupo recebe `WhiteBalance="Custom"` com a mediana dos valores "como disparado" em Kelvin absoluto. Dentro do grupo, a parte iluminada da imagem (o percentil 85 da luminância, ou seja, o palco ou o sujeito) recebe o mesmo brilho. Um grupo escuro sobe como um todo até um mínimo (`KEY_FLOOR_SRGB`). A saturação é comum e a curva aproxima-se 60% da mediana. Cada fotografia recebe ainda uma recuperação tonal: abre `Shadows2012` quando há muitas zonas muito escuras, como o público, e baixa `Highlights2012` quando há zonas queimadas, como ecrãs e projetores. O registo fica em `scores.json`, em `develop.rationale.white_balance` e `develop.scene_group`. Sem LightCraft, ou com `--fast`, o balanço de brancos fica "As Shot".

Os XMP são calibrados com base no motor selecionado e nas referências disponíveis. A revelação pode usar uma fotografia semelhante para levantar sombras e meios-tons, e regista a decisão em `develop.rationale`. O campo `fototeca:ChromaCleanup` é interpretado pelo renderizador da Fototeca. Os editores externos podem ignorá-lo.

## Preferências pedidas pelo utilizador

O perfil predefinido do comando autónomo de revelação é `~/.config/opencode/photo-develop/style-profile.json`, criado se faltar. Para atualizar preferências explicitamente aprovadas, usa `scripts/update_preferences.py --feedback CAMINHO --profile CAMINHO` com Python. O formato consta de [feedback-template.json](feedback-template.json). O programa aprende a diferença entre ajustes sugeridos e aprovados.

O parâmetro `--adjacent-sidecars` copia novos XMP para junto das capturas. Usa-o apenas se o destino pedido for a pasta de origem. Os sidecars adjacentes existentes são preservados.

Para contexto técnico sobre o motor, consulta [a investigação da revelação](../docs/afinar-revelacao-investigacao.md).
