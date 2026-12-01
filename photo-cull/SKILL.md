---
name: photo-cull
description: >
  Pipeline local de pré-culling fotográfico: analisa uma pasta de fotos (JPG/ARW)
  e detecta, automaticamente, fotos com desfoco, motion blur, sobre/subexposição,
  banding de LED e olhos fechados, classificando cada uma em MANTER / REVISAR /
  REJEITAR / INDETERMINADO; agrupa fotos duplicadas/quase-duplicadas e escolhe a
  melhor de cada grupo; produz um relatório HTML centrado em grupos. Usa esta
  skill sempre que o usuário quiser filtrar, "pre-cull", analisar qualidade,
  remover duplicados ou limpar um lote de fotos — por exemplo "remove fotos
  desfocadas", "encontrar fotos sobreexpostas", "reporte de qualidade de fotos",
  "culling de fotos de um evento", "limpa esta pasta de fotos ruins",
  "encontrar fotos com olhos fechados", "remover duplicadas" — mesmo que não diga
  a palavra "culling" explicitamente.
---

# Pré-culling fotográfico (pipeline local)

Analisa uma pasta inteira de fotos e classifica cada uma com base em defeitos
de qualidade: **desfoco**, **desfoque por movimento**, **sobre/subexposição**,
**banding horizontal de LED** e **olhos fechados**. A detecção de olhos usa
FaceLandmarker (MediaPipe) para os landmarks + o classificador OCEC (open/closed
eye) + um indicador de perfil (para não confundir rostos de perfil com olhos
fechados).

Em seguida, **agrupa fotos duplicadas/quase-duplicadas** (mesmo momento capturado
em vários disparos consecutivos) e escolhe a **melhor de cada grupo** (a "cabeça",
com a maior pontuação). A saída é um relatório HTML interativo **centrado em
grupos** (por omissão mostra só a cabeça de cada grupo; expande para ver as
duplicatas) + JSON de scores. É conservador: na dúvida, **manter**; quando o
estado dos olhos não pode ser determinado com confiança, a foto é marcada como
**INDETERMINADO**; ser duplicata não é defeito — uma duplicata limpa fica em
**REVISAR** (redundância), não em REJEITAR.

## Fluxo

### 1. Localizar a pasta de fotos
- A pasta pode conter `.jpg`, `.jpeg`, Sony `.arw` ou pares RAW + JPEG.
  Use `--recursive` para incluir subpastas. Uma pasta sem capturas suportadas
  devolve um erro.
- Dizer quantas fotos foram encontradas.

### 2. Instalar as dependências
O pipeline usa `opencv-python`, `numpy`, `rawpy`, `mediapipe`, `exifread` e
`onnxruntime` (para o classificador OCEC de olhos). Verificar e instalar só o
que falta:

```powershell
python -c "import cv2, numpy, rawpy, mediapipe, exifread, onnxruntime" 2>&1
pip install opencv-python numpy rawpy mediapipe exifread onnxruntime
```

> `--no-faces` dispensa o carregamento dos modelos de olhos e rostos.
> Sem `onnxruntime`, o OCEC é desativado automaticamente e a análise de olhos
> usa só o EAR (geométrico) — ainda funcional.

### 3. Executar a pipeline
Os scripts são embutidos neste skill (em `scripts/`); não é preciso copiá-los.
Use o diretório desta skill (indicado no contexto quando o skill é carregado,
ex.: `C:\Users\USER\.config\opencode\skills\photo-cull`):

```powershell
python <skill-dir>\scripts\run_pipeline.py --source "<pasta-de-fotos>"
```
- Opções:
  - `--no-faces` — pula a detecção de rostos/olhos (mais rápido; o modelo
    do FaceLandmarker não é carregado).
  - `--output <dir>` — diretório de saída (default: `<pasta-de-fotos>/out`).
  - `--recursive` — inclui subpastas e ignora as pastas de saída conhecidas.
  - `--exclude-dir <dir>` — exclui uma pasta de saída personalizada durante a pesquisa recursiva.
- Os modelos estão embutidos em `scripts/models/` (`face_landmarker.task` e
  `ocec_s.onnx`); **não** tentar download de modelos.
- Uma execução de ~300 fotos leva ~2-3 minutos (face detection incluído).
  Se passar de 2 minutos, rode em `background` e leia o log depois.

### 4. Ler os resultados
Saída em `<pasta-de-fotos>/out/`:

| Arquivo | Conteúdo |
|---|---|
| `report.html` | Relatório interativo (filtro MANTER/REVISAR/REJEITAR, miniaturas, métricas por foto, motivo de cada classificação) |
| `metadata.json` | Totais (número de fotos, contagens por categoria, nº de bursts e momentos) |
| `scores.json` | Um record por foto: métricas, EXIF, rostos/olhos, categoria, reasons e grupo (burst/momento, se é duplicata/cabeça) |

Para resumir para o usuário:
1. Ler `metadata.json` (contagens).
2. Ler os records de `scores.json` com categoria `REJECT` e `REVIEW` (arquivo pode ser grande: use `ctx_execute_file` para filtrar, não leia inteiro).
3. Resumir: quantas manter/revisar/rejeitar; as principais causas (ex.: "7 fotos rejeitadas por baixa nitidez"); listar as `N` fotos rejeitadas pelos nomes; mencionar o caminho do `report.html`.

### 5. Mostrar o relatório
Se houver uma ferramenta de renderização/abertura de arquivos para o usuário,
ofereça abrir o `report.html`. O relatório tem filtros clicáveis.

## Como as métricas funcionam (resumo)

Tudo é calculado numa cópia downscaleeada (~1600 px de largura) para velocidade:

- **Nitidez** = std de (imagem − imagem desfocada com Gaussian blur, σ=5).
  Robusta a cenas com grandes áreas planas. `SHARP_REJECT`/`SHARP_KEEP` em `config.py`.
- **Motion blur** = razão min/max dos gradientes de Sobel (x vs y). Razo baixa
  significa energia direcional forte (desfoque por movimento). Só é rejeito em
  conjunto com baixa nitidez.
- **Exposição** = fração de pixels clipados nos highlights (≥250) e nas sombras
  (≤5) + luminância média. `HIGHLIGHT_CLIP_REJECT`/`SHADOW_CLIP_REJECT`.
- **Banding de LED** = concentração do pico mais forte do espectro (FFT da
  média por linha) na banda de períodos finos (2–100 px). LED/fluorescente
  produz listras periódicas finas; gradiente suave e ruído têm espectro plano.
- **Olhos fechados** = combinação de três sinais por rosto detectado:
  1. **EAR** (Eye Aspect Ratio) a partir dos landmarks do FaceLandmarker —
     EAR baixo = olhos parecem fechados.
  2. **OCEC** — classificador aprendido (open/closed eye) aplicado a recortes
     de cada olho (24×40 px). Confirma o EAR quando o recorte é grande o
     suficiente.
  3. **Perfil/frontalidade** — razão eye-span/ear-span; rostos de perfil têm
     razão alta e o estado dos olhos não é confiável.

  O estado do rosto resulta em OPEN / CLOSED / INDETERMINATE. INDETERMINATE é
  usado quando o rosto é pequeno demais, está de perfil, os olhos são pequenos
  demais para o OCEC, ou os sinais (EAR vs OCEC) conflitam.

  A detecção roda sobre a imagem inteira + uma grade de tiles sobrepostos
  (para capturar rostos pequenos).

## Agrupamento de duplicadas / quase-duplicadas

O objetivo é reduzir sequências de disparos consecutivos (o mesmo momento
capturado várias vezes) a um único grupo com a melhor foto como "cabeça".

1. **Bursts (sequências)** — fotografias com números de frame consecutivos
   (gape ≤ `MAX_FRAME_GAP`) formam uma sequência de disparos. O tempo/EXIF é um
   sinal de suporte, nunca o único critério.
2. **Momentos (clusters de quase-duplicado)** — dentro de cada burst, fotos que
   são parecidas em **hash perceptual** *e* próximas na sequência de disparos são
   o "mesmo momento". Usa-se:
   - **pHash** (perceptual hash, DCT 16×16, 256 bits) — sinal principal.
   - **dHash** (difference hash, 16×16 gradiente, 256 bits) — sinal de suporte,
     aplicado só quando o pHash está na zona liminar.
   - A semelhança é a distância de Hamming entre os bytes dos hashes (menor =
     mais parecidas).
3. **Proximidade de frame** — duas fotos só são o "mesmo momento" quando estão a
   no máximo `SAME_MOMENT_MAX_FRAME_GAP` frames de distância. Isso é essencial em
   fotografia de evento: o palco/fundo é constante ao longo do evento, então
   momentos diferentes (pessoas diferentes) podem ter hashes parecidos; sem essa
   restrição, fotos de momentos distintos seriam agrupadas erradamente.
4. **Complete-linkage agglomerative clustering** — dois clusters só se fundem se
   **todos** os pares cruzados forem do mesmo momento. Isso evita cadeias
   transitivas (A~B, B~C mas A não ~C) que fundiriam fotos distintas.
5. **Cabeça do grupo** — a foto com a maior pontuação de qualidade (do scoring
   existente) é a cabeça; as restantes são "duplicatas" dela.

Critério de "mesmo momento": pHash com distância de Hamming < `PHASH_DUP_THRESHOLD`
(64); se o pHash for liminar (64–96), aceita-se só se o dHash também for muito
próximo (`DHASH_DUP_THRESHOLD` = 32). Fotografias sem semelhantes formam grupos
individuais (tamanho 1).

## Classificação

- Na seleção automática, a triagem compara a estrutura de fotografias próximas
  no tempo. Pode escolher a alternativa mais nítida e melhor iluminada mesmo
  quando os hashes divergiram com a exposição. O relatório identifica a
  alternativa escolhida.
- Para uma fotografia mais escura com uma referência suficientemente
  semelhante, `exposure_anchor` regista a referência, a região medida e o
  limite de correção. Rostos distantes podem servir para medir luz sem
  influenciar a decisão sobre olhos fechados.

- **REJEITAR** — evidência clara de defeito (muita baixa nitidez + motion blur,
  >12% clip nos highlights, >15% clip nas sombras, banding extremo, olhos
  fechados com confiança).
- **REVISAR** — problemas moderados/limulares (nitidez média, leve clip,
  banding leve, possível piscada).
- **MANTER** — sem problemas relevantes.

A decisão é conservadora: na dúvida, manter. Nunca rejeitar por um único
sinal fraco.

## Ajustar os limiares

Se o usuário pedir mais/menos rigor, edite `scripts/pipeline/config.py`
(valores principais: `SHARP_REJECT`, `SHARP_KEEP`, `HIGHLIGHT_CLIP_REJECT`,
`SHADOW_CLIP_REJECT`, `BANDING_REJECT`, `BANDING_OK`, `EAR_CLOSED`,
`EAR_WARN`, `FACE_MIN_DET_CONF`; para agrupamento de duplicadas:
`PHASH_DUP_THRESHOLD`, `DHASH_DUP_THRESHOLD`, `SAME_MOMENT_MAX_FRAME_GAP` e
`MAX_FRAME_GAP`) e reexecute. Os valores embutidos foram tunidos num lote de
fotos de evento (indoor, LED) e são conservadores.

## Limitações conhecidas (dizer ao usuário se relevante)

- O FaceLandmarker está calibrado para rostos **frontais**. Rostos de perfil
  ou 3/4 frequentemente não são detectados → a regra dos olhos fechados pode
  não disparar nesses ângulos.
- Banding é uma heurística espectral; apenas casos extremos são flaggados.
- Para pares, as métricas usam o JPEG e os EXIF são complementados pelo ARW.
  Para ARW isolado, as métricas usam a pré-visualização embutida ou uma
  descodificação local. O relatório guarda a origem e o identificador por captura.
- Não há classificação por composição, foco criativo ou "conteúdo" — só
  defeitos técnicos.

## Troubleshooting

| Problema | Solução |
|---|---|
| `ModuleNotFoundError: mediapipe` | `pip install mediapipe` (download grande; pode demorar) |
| `FileNotFoundError` no modelo | Verificar que `scripts/models/face_landmarker.task` existe; caso contrário, reinstalar a skill |
| `mp.ImageFormat.SRGB` não existe | Versão antiga de mediapipe; `pip install --upgrade mediapipe` |
| Pipeline muito lenta em muitos arquivos | Adicionar `--no-faces`; rodar em background |
| `out/` não criada | O diretório é criado automaticamente; verificar `--output` e permissões de escrita na pasta das fotos |
| Todas as fotos "MANTER" | O lote pode ser de qualidade uniformemente boa; conferir as métricas em `scores.json` e ajustar limiares se necessário |
