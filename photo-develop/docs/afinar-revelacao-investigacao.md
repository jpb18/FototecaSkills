# photo-develop: porque não afina — diagnóstico e métodos de melhoria

Investigação da skill `photo-develop` sobre uma sessão de teste. As medições abaixo usam identificadores de imagem anonimizados.

Conclusão curta: o motor de revelação atual **não tem quase nenhum parâmetro
para afinar** (o sidecar mexe só em exposição, sombras e altas-luzes, com limites
muito baixos), e **o preview não mostra o sidecar** — é um render diferente do
que produz a exportação. O problema não é o fotógrafo: são três lacunas de
arquitetura, todas corrigíveis.

---

## 1. Sumário executivo

1. **O sidecar está quase todo a zero.** Em 71 XMP: `Whites`, `Blacks`,
   `Contrast`, `Texture`, `Clarity`, `Vibrance` e `Saturation` = 0 em 100% dos
   ficheiros; `Highlights` ≠ 0 em 5; `Exposure` entre −0,33 e +0,70 EV;
   `Sharpness=35` e `ColorNoiseReduction=25` fixos.
2. **O preview não representa o sidecar.** Só aplica `Exposure2012` com
   `ImageEnhance.Brightness`, sobre um decode LibRaw ~3 EV mais escuro do que o
   JPEG da câmara. Resultado medido: mediana de luminância 0,24–0,39 contra
   0,30–0,58 do JPEG; croma 30–45% mais baixo; sombras esmagadas.
3. **Três renderizadores, três baselines.** O preview usa LibRaw
   `no_auto_bright=True`; a exportação usa LightCraft (presente em
   `C:\Program Files\LightCraft\lightcraft-cli.exe`) por `--renderer auto`; o
   `photo-develop` não recebe `--lightcraft-cli` do `photo-export`. As mesmas
   definições produzem imagens diferentes.
4. **As métricas vêm do JPEG, não do RAW.** `mean_lum`, `hl_clip`, `sh_clip` são
   calculados sobre o JPEG já revelado pela câmara. Usá-los para decidir
   exposição/altas-luzes conta duas vezes a curva da câmara e nunca vê o
   headroom real do RAW.
5. **A seleção do develop não chega ao export.** 12 dos 83 exportados não têm
   sidecar: 9 líderes `REJECT` e 3 `INDETERMINATE` que o develop exclui de
   propósito.

Prova de conceito (mesma sessão, 6 frames): um motor com curva de tom por
percentis + croma com luminância preservada baixa o erro médio em OKLab de
**0,1177 → 0,0392 (−67%)** face ao JPEG da câmara; só a curva de 256 pontos já
chega a **0,028–0,033**.

**Estado: implementado.** O motor descrito neste relatório está no
`run_pipeline.py` atual (motor v12): baseline por frame, curva residual em
`ToneCurvePV2012`, croma corrigido sobre o render real, grupo de cena,
nitidez/NR adaptativos e preview pelo mesmo renderizador. Medido nos 71 frames
desta sessão, sobre os previews entregues: erro de tom OKLab médio **0,0088**
(anterior: 0,118 no preview, 0,040 na exportação), razão de croma **0,994** e
ΔE por píxel 0,0155. Ver §5.1.

---

## 2. O que existe hoje

```
photo-cull ──scores.json──> photo-develop ──XMP + preview + report──> photo-render ──> Export
                               │
                               └─ settings_for(): heurística sobre métricas do JPEG
```

- `scripts/run_pipeline.py:settings_for()` — única função que decide a revelação.
- `make_preview()` — `ImageEnhance.Brightness(2**ev)` sobre um decode LibRaw.
- `write_xmp()` — escreve 18 campos `crs:*`, `ProcessVersion=11.0`.
- `update_preferences.py` — aprende desvios escalares de um perfil, a partir de
  feedback aprovado.

O contrato diz "conservative estimates". O problema é que "conservador" acabou
por significar "quase identidade".

---

## 3. Diagnóstico com medições

### 3.1 O sidecar não tem alavancas

71 sidecars gerados nesta sessão:

| Campo | min | max | ≠ 0 |
|---|---:|---:|---:|
| Exposure2012 | −0,33 | +0,70 | 69 |
| Highlights2012 | −35 | 0 | 5 |
| Shadows2012 | 0 | +15 | 46 |
| Whites2012 | 0 | 0 | 0 |
| Blacks2012 | 0 | 0 | 0 |
| Contrast2012 | 0 | 0 | 0 |
| Texture / Clarity2012 | 0 | 0 | 0 |
| Vibrance / Saturation | 0 | 0 | 0 |
| Sharpness | 35 | 35 | 71 |
| LuminanceSmoothing | 0 | 30 | 11 |
| ColorNoiseReduction | 25 | 25 | 71 |
| ToneCurveName2012 | Linear | | 71 |
| WhiteBalance | As Shot | | 71 |

Não há curva de tom própria, nem contraste, nem cor, nem recuperação de altas
luzes, nem correção de lente. Em Lightroom, abrir estes sidecars dá uma imagem
praticamente igual ao default — não há o que afinar.

### 3.2 O preview mente

Comparação com o JPEG da câmara (mediana OKLab L / croma médio):

| Frame | JPEG câmara | Preview atual | Export LightCraft |
|---|---:|---:|---:|
| FRAME-01 | 0,478 / 0,021 | 0,367 / 0,015 | 0,540 / 0,023 |
| FRAME-02 | 0,578 / 0,075 | 0,381 / 0,043 | 0,560 / 0,072 |
| FRAME-03 | 0,523 / 0,073 | 0,383 / 0,043 | 0,549 / 0,075 |
| FRAME-06 | 0,297 / 0,041 | 0,239 / 0,031 | 0,348 / 0,048 |

O preview é o único elo escuro. E como só aplica exposição, mesmo que o sidecar
tivesse sombras/curva/cor o fotógrafo não as veria.

### 3.3 Três baselines diferentes

Medido em luminância linear mediana, o decode `no_auto_bright=True` está
**3,1–3,5 EV abaixo** do JPEG da câmara. O `Exposure2012=+0,35` do sidecar é
aplicado a esse baseline no preview, mas a exportação LightCraft parte de um
baseline já próximo do JPEG. É por isso que a exportação sai bem (ΔE 0,02–0,06
face ao JPEG) e o preview não.

Consequência importante: qualquer curva de tom calculada a partir do decode
LibRaw **não pode** ser escrita tal e qual no XMP — seria aplicada por cima do
baseline do Lightroom/LightCraft e duplicaria o brilho. A curva tem de ser um
**delta** face a um baseline calibrado. Isto é o ponto mais delicado de toda a
investigação.

### 3.4 Métricas do JPEG, decisões para o RAW

`photo-cull` mede `mean_lum`, `hl_clip` (≥250), `sh_clip` (≤5) sobre o JPEG.
`settings_for()` converte isso em `ev = clamp((112 − mean_lum)/75, ±0,7)`. Duas
consequências:

- O alvo 112 é um cinzento de imagem já revelada; no RAW esse número não
  significa nada.
- O `hl_clip` do JPEG é clipping *depois* da curva da câmara. O RAW pode ter
  1–2 EV de headroom que o pipeline nunca vê.

### 3.5 Recuperação de altas luzes: existe e não é usada

Nos frames mais queimados (FRAME-09, FRAME-08):

| | modo Clip | modo Blend |
|---|---:|---:|
| pixels a 255 | 7,6% / 7,4% | 0,0% / 0,0% |
| cinzento médio na zona | 252 | 213 |

O `HighlightMode.Blend` do LibRaw recupera 100% dos pixels estourados. Nesta
sessão a zona é um ecrã de projeção branco liso, por isso ganha-se rolloff suave
e não detalhe — mas o ganho é real e o pipeline usa o modo `Clip` implícito.

### 3.6 A seleção não chega ao export

Exportados: 83. Com sidecar: 71. Os 12 restantes são líderes `REJECT` (9) e
`INDETERMINATE` (3) que `run_pipeline.py` exclui deliberadamente. O
`photo-render` exporta todos os keepers do cull, ignorando a decisão do develop.

### 3.7 Código morto e documentação inconsistente

- `pipeline/raw.py`: `decode_linear`, `decode_linear_camera_wb`,
  `camera_wb_gains` e `decode_size` nunca são chamados.
- `SKILL.md` diz "rawpy, Pillow e standard library"; o código exige `numpy`,
  `cv2` e `rawpy` (e a importação de `cv2` em `raw.py` é obrigatória).
- `config.py` declara `CONSISTENCY_*` para consistência por cena; não é usado.
- `crs:CameraProfile="Adobe Color"` é reportado como não suportado pelo
  `photo-export` (71 instâncias) e `crs:Temperature=0` com `As Shot` não tem
  efeito.

---

## 4. Métodos para afinar (por ordem de impacto)

### M1. Baseline calibrado — pré-requisito para tudo (impacto alto, esforço baixo)

Um único renderer de referência, com `Exposure=0` a produzir o que o Lightroom
mostraria. Duas opções:

- **A (mais simples):** usar o LightCraft CLI também no develop (auto-deteção,
  como o `photo-render` já faz) e tratar o render dele como baseline. A
  exportação desta sessão prova que, com definições ~0, ele fica a ΔE 0,02–0,06
  do JPEG da câmara.
- **B (sem dependência):** calibrar o decode LibRaw com um fator de baseline
  por modelo de câmara, estimado uma vez a partir do JPEG embutido
  (`rawpy.extract_thumb()`) ou do `.JPG` irmão; guardar em
  `~/.config/opencode/photo-develop/camera-baselines.json`.

Sem M1, qualquer curva é interpretada no sítio errado.

### M2. Curva de tom por âncoras/percentis → `ToneCurvePV2012` (impacto muito alto)

Em vez de 4 sliders, calcular uma curva monótona a partir de percentis do RAW
(p0,5 / p50 / p99,5) e dos pontos preto/branco do sensor
(`black_level_per_channel`, `white_level`), e escrevê-la como curva de 256
pontos:

- `crs:ToneCurveName2012 = "Custom"` + `crs:ToneCurvePV2012` (pares "x, y").
- `crs:ParametricShadows/Darks/Lights/Highlights` para ajustes grosseiros por
  zona (mais legíveis no Lightroom do que uma curva opaca).
- `Exposure2012` continua a ser o nó de gama média, mas derivado da âncora, não
  de `mean_lum`.

Isto é suportado ponta-a-ponta: o `photo-render` já lê e aplica
`ToneCurvePV2012` no backend `builtin` (ordem: WB/exposição em linear → zonas →
curva → saturação/vibrance).

Prova: só esta curva, nos 6 frames, dá ΔE médio 0,028–0,033 contra 0,117 do
preview atual.

### M3. Recuperação de altas luzes no RAW (impacto alto, esforço baixo)

- `rawpy.postprocess(..., highlight_mode=rawpy.HighlightMode.Blend)` (ou
  `ReconstructDefault`) e `output_bps=16`.
- Detetar clipping **por canal** no RAW; se só um canal saturou, há recuperação
  real de cor.
- Traduzir para `Highlights2012`/`Whites2012` negativos apenas onde há
  headroom; nunca inventar detalhe em branco liso.
- Evitar o magenta: o Blend do LibRaw já neutraliza; validar com máscara.

### M4. Sombras com máscara de ruído (impacto médio-alto)

- `Shadows2012` positivo só até ao ponto em que o ruído medido na sombra
  ultrapassa um limiar (estimar σ em patches planos via MAD).
- Levantar sombras em curva (toe) e não em ganho global; proteger pretos com
  `Blacks2012` para não acinzentar.
- Em ISO 1250+ (11 frames desta sessão) reduzir o levantamento e aumentar NR.

### M5. Contraste local → `Texture`/`Clarity` (impacto médio, esforço médio)

- Guided filter ou CLAHE em luminância (OpenCV tem `cv2.createCLAHE`), com
  ganho limitado (0,6–1,4) para não esmagar nem haloizar.
- `Texture` ≈ detalhe fino; `Clarity` ≈ detalhe médio. O XMP aproxima; o
  preview/LightCraft aplicam de facto.
- Na prova, o contraste local foi o que mais afastou do JPEG (ΔE p95 0,17), por
  isso deve ser um *look* opcional e limitado, não o default.

### M6. Nitidez e NR adaptativos (impacto médio, esforço baixo)

- `Sharpness` fixo a 35 é arbitrário. Calcular a partir de:
  resolução, `sharpness` (std do high-pass) já medido pelo cull, e raio de
  nitidez inverso à resolução.
- Máscara de arestas (`SharpenEdgeMasking`) para não amplificar ruído no céu.
- NR: ISO + σ medido; `ColorNoiseReduction` separado do luma; usar
  `fbdd_noise_reduction`/`noise_thr` no decode de preview.
- Demosaic: `AMaZE`/`VCD` no preview dá mais detalhe que o default.

### M7. Balanço de brancos com prior de pele (impacto médio, esforço médio)

- Manter `As Shot` como base (a câmara acerta no ambiente quente).
- Correção fina só se houver patches neutros: estimador Shades-of-Gray (p≈6)
  ou Gray-Edge em zonas de baixa saturação; converter para ΔTemperature/ΔTint
  em Kelvin, limitado (±300 K / ±8 tint).
- Proteger tons de pele com as caixas de rosto que o `photo-cull` já guarda:
  não deslocar o matiz laranja; HSL limitado a ±10.
- O `profile.preferences.white_balance = "as-shot"` já está certo; o que falta
  é o *fine trim* opcional.

### M8. Consistência por cena/grupo (impacto alto em eventos, esforço médio)

- `config.py` já prevê buckets de ISO e hora; usá-los para agrupar.
- Resolver uma curva/look por grupo e deltas pequenos por frame, para evitar
  saltos de brilho entre keepers da mesma sequência.
- É o que faz um conjunto parecer "revelado" e não "cada foto por si".

### M9. Banding de LED (impacto médio nesta sessão, esforço baixo)

- O cull já mede `banding` (energia periódica nas linhas). Adicionar destripe
  (subtrair a média de linha filtrada) no preview e no export; o XMP não
  exprime isto — tem de ser resolvido no renderer.

### M10. Aprender do feedback (impacto alto a prazo, esforço médio)

- Hoje `update_preferences.py` soma desvios escalares. Substituir por uma
  regressão ridge (ou gradient boosting pequeno, offline) de
  `estatísticas da imagem → settings aprovados`, com limites por campo e
  validação por sessão.
- Determinístico na inferência, local, sem rede. Permite aprender "este
  fotógrafo levanta sempre sombras +10 em palco".
- Alternativa: um LUT 3D (Hald CLUT) por câmara/look, aplicado no preview e no
  export; o XMP não guarda LUTs, mas o DCP/perfil guarda.

### Tabela de prioridade

| Método | Impacto | Esforço | Onde |
|---|---|---|---|
| M1 baseline único | crítico | baixo | develop + export |
| M2 curva de tom | muito alto | médio | `settings_for`, `write_xmp` |
| M3 altas luzes RAW | alto | baixo | `raw.py`, `settings_for` |
| M8 consistência de cena | alto | médio | novo `scene.py` |
| M7 WB fino | médio | médio | novo `wb.py` |
| M4 sombras c/ ruído | médio-alto | baixo | `settings_for` |
| M6 nitidez/NR | médio | baixo | `settings_for` |
| M5 contraste local | médio | médio | preview/LightCraft |
| M9 banding | médio | baixo | renderer |
| M10 feedback | alto (prazo) | médio | `update_preferences.py` |

---

## 5. Prova de conceito

`docs/prototype_tone_match.py` (rawpy + numpy + cv2, CPU, sem rede):

1. decode com WB da câmara e `HighlightMode.Blend`, 16 bits;
2. curva de 256 pontos por percentis em log-luminância;
3. croma escalado com luminância preservada;
4. contraste local e nitidez limitados.

Resultados (OKLab ΔE, média/p95, contra o JPEG da câmara):

| Frame | RAW | Preview atual | Protótipo |
|---|---:|---:|---:|
| FRAME-01 | 0,246 | 0,112 | 0,039 |
| FRAME-02 | 0,296 | 0,185 | 0,034 |
| FRAME-03 | 0,262 | 0,139 | 0,038 |
| FRAME-05 | 0,262 | 0,126 | 0,048 |
| FRAME-06 | 0,155 | 0,061 | 0,033 |
| FRAME-07 | 0,215 | 0,085 | 0,044 |
| **média** | 0,239 | 0,118 | **0,039** |

Só a curva (sem croma/local/nitidez): 0,028–0,033 nos quatro primeiros. Ou
seja, **~90% do ganho vem do tom global**, e o resto é refinação.

Isto mede fidelidade a um alvo (o JPEG da câmara), não mérito artístico. O valor
prático é provar que o motor consegue *atingir* um alvo de forma controlada — o
que antes não conseguia.

### 5.1 Motor implementado (v4), medido no pipeline completo

Duas alterações de desenho face ao protótipo, ambas vindas de medição:

- **A curva é residual face ao renderizador, não face ao decode.** Medido: o
  "identity render" do LightCraft não é uma função fixa do decode LibRaw (erro de
  previsão 15–22% na mediana, 30–83% no p90 quando se tenta uma calibração única
  por sessão). Por isso a baseline é medida **por frame**: uma renderização
  neutra, a 1024 px, com o mesmo executável que fará a exportação.
- **O alvo é o JPEG da câmara** (ou a miniatura embutida, quando falta o JPG),
  porque é um alvo coerente por sessão e independente do RAW.

Custo: ~7 s/frame (baseline + preview + uma passagem de correção de croma em
62 dos 71 frames). Um segundo run não faz nada (cache por fingerprint do RAW,
do registo e do perfil).

Como se mede: o erro que interessa é o de **tom e croma**, não o de píxel. O
renderizador aplica a sua própria correção de lente (≈1% de zoom), por isso uma
diferença píxel-a-píxel castiga frames com ecrã queimado ou arestas duras mesmo
quando o tom está certo. A métrica primária compara as distribuições de
luminância OKLab (13 percentis) e a razão de croma; o ΔE por píxel fica como
referência.

| Medida (71 frames) | Preview antigo | Export antigo | Motor v12 |
|---|---:|---:|---:|
| Erro de tom (OKLab L, média dos percentis) | 0,118 | 0,040 | **0,0088** |
| Pior frame (erro de tom) | 0,185 | 0,058 | **0,0458** |
| Razão de croma (1,0 = alvo) | 0,74 | 0,95 | **0,994** |
| Pré-visualização == exportação | não | — | sim (mesmo XMP, mesmo render) |
| `ToneCurvePV2012` no XMP | não | — | 256 pontos |
| Campos XMP não suportados na exportação | `CameraProfile` | `CameraProfile` | **nenhum** |

Verificação ponta-a-ponta pelo `photo-export` (4 frames, `--sample 4`), ΔE por
píxel contra o JPEG da câmara:

| Frame | Export antigo | Export novo |
|---|---:|---:|
| FRAME-01 | 0,0495 | **0,0147** |
| FRAME-02 | 0,0240 | **0,0186** |
| FRAME-03 | 0,0270 | **0,0160** |
| FRAME-04 | 0,0307 | **0,0262** |
| **média** | 0,0328 | **0,0189** |

Com `--no-lightcraft` (renderizador interno, noutra máquina) o erro de tom
medido é 0,029: pior, mas coerente consigo mesmo (preview e exportação usam o
mesmo código), e sem dependências externas.

O que não fecha por completo, e porquê:

- O tom residual é *jitter por percentil* (não monótono): em FRAME-04 o p30 está
  3% acima e o p40 0,6% acima. Uma curva monótona não corrige isso; vem da curva
  de contraste própria do LightCraft.
- O croma ficou a 0,6% do alvo em média depois da passagem de correção; o ganho
  por unidade de `Saturation` varia com a imagem, por isso uma passagem chega a
  1–2%, não a zero.

---

## 6. Arquitetura proposta

```
                 ┌─ análise RAW (16-bit, linear, Blend)
 frame ──────────┤    percentis por canal, clipping RAW, σ de ruído,
                 │    patches neutros, rostos do cull, banding
                 ▼
            modelo de tom ──> curva 256 pts + âncoras
                 │
                 ├─ cor: croma alvo, WB fino, HSL protegido
                 ├─ detalhe: nitidez/NR/contraste local (look opcional)
                 ├─ cena: curva de grupo + deltas
                 ▼
            XMP (curva + paramétricos + cor) ──> renderer único (LightCraft ou builtin calibrado)
                 │
                 └─ preview = exatamente o XMP aplicado ao baseline
```

Regras:
- O preview é o resultado do **mesmo** caminho de render que a exportação.
- A curva é um **delta** face ao baseline calibrado; `Exposure=0` = baseline.
- Cada número no XMP tem uma razão registada em `scores.json` (`rationale`),
  para o relatório poder explicar "porquê +8 de sombras".
- Determinismo: mesmos bytes de entrada → mesmos bytes de saída.

---

## 7. Plano de implementação — estado

### P0 — corrigido

1. ✅ `photo-export`: auto-deteção do LightCraft (`sibling.find_lightcraft_cli`) e
   `--lightcraft-cli` passado ao develop, para o sidecar ser calibrado no
   renderizador que produz a exportação.
2. ✅ `photo-develop`: o preview é o sidecar aplicado pelo mesmo renderizador;
   o fallback interno aplica exposição em luz linear, zonas, curva e
   saturação/vibrance (não só brilho).
3. ✅ `photo-render`: novo `--require-xmp`; `photo-export` liga-o sempre que o
   develop correu, para não exportar frames sem sidecar. Os 12 frames que o
   develop exclui deixam de aparecer na pasta `Export` e passam a ser contados
   como `skipped` no `summary.json`.
4. ✅ Código morto removido, `SKILL.md` corrigido (dependências e flags reais).

### P1 — feito

5. ✅ `pipeline/analyze.py`: clipping por canal bayer, headroom em stops, σ de
   ruído por MAD, energia de banding por FFT das linhas, cast neutro com
   confiança, JPEG irmão ou miniatura embutida como alvo.
6. ✅ `pipeline/tone.py`: curva de 256 pontos em log-luminância, `LUT → pontos`,
   `Exposure` por medianas, `Vibrance` por razão de croma, forma da curva (toe e
   shoulder) para o relatório. Sem `Parametric*`: a curva é a fonte de verdade e
   os paramétricos seriam uma segunda interpretação do mesmo tom.
7. ✅ `settings_for()` substituído por `develop_plan()`; a fórmula
   `(112 − mean_lum)/75` desapareceu.
8. ⚠️ `pipeline/color.py` não existe como ficheiro separado: a matemática de cor
   está em `tone.py` (croma, OKLab) e o WB fino em `analyze.py`. HSL protegido
   por rostos **não** foi escrito: o `photo-render` reporta HSL como não
   suportado, e escrever campos que a exportação ignora seria enganador.
9. ✅ `pipeline/scene.py`: grupos ISO + 5 minutos, mediana de escalares e da
   curva, mistura 70/30.

### P2 — parcialmente feito

10. ⚠️ Nitidez e NR são adaptativos (σ de ruído e ISO). Contraste local
    (`Texture`/`Clarity`) continua a 0 de propósito: é um *look*, não uma
    correção, e foi o que mais afastou o resultado do alvo.
11. ⚠️ Banding é medido e reportado por frame; o destripe no renderizador ainda
    não está implementado (o LightCraft não expõe esse controlo).
12. ✅ `update_preferences.py`: regressão ridge sobre features do frame, com
    fallback para a média quando há menos de 8 edições aprovadas.
13. ⚠️ Calibração por câmara não é necessária com baseline por frame; fica como
    otimização para o modo `--fast`.

### Ficheiros tocados

```
photo-develop/scripts/pipeline/analyze.py      (novo) análise do RAW
photo-develop/scripts/pipeline/tone.py         (novo) cor + curva
photo-develop/scripts/pipeline/renderer.py     (novo) baseline + preview
photo-develop/scripts/pipeline/scene.py        (novo) consistência por cena
photo-develop/scripts/pipeline/style.py        (novo) perfil / ridge
photo-develop/scripts/run_pipeline.py          (reescrito: develop_plan, write_xmp, 3 passagens)
photo-develop/scripts/pipeline/config.py       (ENGINE_VERSION, resoluções, limites)
photo-develop/scripts/update_preferences.py    (reescrito: ridge)
photo-develop/scripts/tests/test_pipeline.py   (novo: 18 testes)
photo-render/scripts/pipeline/cli.py           (--require-xmp, counts.skipped)
photo-export/scripts/pipeline/{cli,stages,sibling}.py  (CLI no develop, --require-xmp)
```

---

## 8. Critérios de aceitação

| Critério | Alvo |
|---|---|
| Baseline: `Exposure=0` vs JPEG da câmara | \|Δ mediana L\| ≤ 0,03 |
| Fidelidade ao alvo escolhido | ΔE_OK médio ≤ 0,04; p95 ≤ 0,12 |
| Sem clipping novo de sombras | ≤ +0,5 pp face ao alvo |
| WYSIWYG preview ↔ export | ΔE_OK ≤ 0,02 |
| Determinismo | mesmos inputs → mesmos bytes |
| Segurança | origem só lida; sidecars existentes preservados |
| Regressão | nenhum frame pior que o preview atual em ΔE |

Testar em `--sample 8` antes de correr a sessão inteira; comparar também à mão
3 frames (um claro, um escuro, um com ecrã queimado).

---

## 9. Riscos e limites

- **Dupla aplicação da curva.** O risco número um. Calcular sempre o delta face
  ao baseline do renderer; nunca a partir do decode escuro.
- **Paridade ACR.** O LightCraft não é Camera Raw. Validar uma amostra no
  Lightroom antes de adoção em lote (a skill já o diz).
- **Perfis de câmara.** `CameraProfile="Adobe Color"` funciona no Lightroom
  recente; um DCP de câmara (Sony) daria cor mais fiel, mas não é suportado pelo
  LibRaw/rawpy.
- **Aesthetic truth.** O motor continua a não julgar expressão, intenção ou
  recorte; essas decisões ficam no agente visual/fotógrafo.
- **Custo.** Análise RAW completa ~1–2 s/frame; usar proxy 1024–1600 px e
  checkpoint como hoje.
- **`photo-cull` intocado.** As métricas do cull continuam a ser entrada
  read-only; o novo módulo mede o RAW por conta própria.

---

## 10. Anexos

- `docs/prototype_tone_match.py` — protótipo executável.
- Medições reproduzíveis: `python docs/prototype_tone_match.py <source> <preview_dir>`.
- Fonte dos campos XMP: ExifTool `TagNames/XMP` (família `XMP-crs`);
  `ToneCurvePV2012` e `Parametric*` confirmados.
- LibRaw: `highlight` 0=clip, 1=unclip, 2=blend, 3+=rebuild; `rawpy.HighlightMode`
  expõe `Clip`, `Blend`, `ReconstructDefault`.
