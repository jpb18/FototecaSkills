# Interpretar e afinar a triagem

`scores.json` contém um registo por captura. Para um par RAW + JPEG, a análise usa o JPEG e complementa os EXIF com o ARW. Para ARW isolado, usa a pré-visualização integrada ou descodifica um proxy. `source_file` identifica a origem para as etapas seguintes e `asset_id` distingue nomes iguais em subpastas.

- `category` é a decisão técnica final. `KEEP` e `REVIEW` só avançam no automático quando também têm `is_keeper: true`. `REJECT` indica um defeito e `INDETERMINATE` indica evidência insuficiente. `reasons` explica a classificação.
- `cluster`, `duplicate_of` e `editorial_alternative` ajudam a comparar imagens do mesmo momento. A comparação estrutural pode encontrar alternativas mesmo com exposição diferente. `exposure_anchor`, quando existe, fornece uma referência à revelação.
- Uma face pequena ou de perfil pode ficar sem avaliação dos olhos. Algumas faces distantes servem apenas para medir luz. As classificações são sinais técnicos e a presença de faixas de luz é avaliada por heurística.

Para alterações pedidas aos limiares, consulta `scripts/pipeline/config.py` para nitidez, clipping, banding, olhos e agrupamento; `scripts/pipeline/rank.py` para a classificação; e `scripts/pipeline/editorial.py` para alternativas e referências de exposição. Valida a mudança numa amostra com casos limítrofes antes de a aplicar ao lote.

Usa `--exclude-dir CAMINHO` para excluir um destino personalizado quando usas `--recursive`. Se faltar MediaPipe ou outro pacote, corrige a instalação a partir dos requisitos do projeto. `--no-faces` evita o processamento de rostos, mas continua a precisar de MediaPipe para importar o módulo. Os modelos de análise estão em `scripts/models/`.
