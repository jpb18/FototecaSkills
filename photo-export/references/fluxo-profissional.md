# Fluxo profissional de pós-processamento

Este documento descreve como um fotógrafo profissional trata uma sessão completa e como cada passo corresponde às skills. Lê-o quando o pedido falar de consistência entre fotografias, de critérios de edição ou de lacunas da pipeline.

## Os passos de um profissional

1. **Importar e proteger.** Copia os cartões para uma pasta por sessão. Não altera os originais e trabalha sobre XMP ou cópias.
2. **Triagem (culling).** Rejeita primeiro o que está tecnicamente falhado: desfoque, tremido, olhos fechados e exposição perdida. Depois escolhe a melhor imagem de cada momento e evita entregar várias quase iguais.
3. **Agrupar por luz.** Junta as fotografias tiradas com a mesma luz e as mesmas definições, por exemplo um palco ao longo de um discurso. A edição é feita por grupo e não fotografia a fotografia.
4. **Editar uma imagem de referência e sincronizar.** Num grupo, corrige uma fotografia e copia as definições para as restantes. Usa o mesmo balanço de brancos, a mesma exposição para a mesma luz, o mesmo contraste e a mesma cor.
   - O balanço de brancos automático da câmara muda entre disparos. Por isso, o profissional nunca o mantém "como disparado" numa sequência.
   - Mantém o ambiente da luz, como o calor de um palco, mas de forma igual em todo o grupo.
5. **Ajustes finos por fotografia.** Corrige apenas o que realmente difere: uma imagem mais escura, um reflexo ou um ecrã LED.
6. **Geometria.** Endireita horizontes e verticais e recorta só quando melhora a composição. Na dúvida, mantém o enquadramento original.
7. **Retoque.** Faz redução de ruído conforme o ISO, nitidez moderada e limpeza de distrações pequenas. O retoque de pele é feito só a pedido.
8. **Exportar.** Usa sRGB para ecrã e web, com qualidade alta e nitidez de saída. Pode criar versões em tamanho reduzido quando são pedidas.
9. **Organizar e entregar.** Usa nomes consistentes, uma pasta de entrega separada e metadados de autoria. O trabalho intermédio fica fora da entrega.

## Como as skills cobrem estes passos

| Passo | Skill | Estado |
| --- | --- | --- |
| 1 | `photo-export` | Os originais nunca são alterados, e o trabalho e a entrega ficam em pastas próprias. |
| 2 | `photo-cull` | Deteta defeitos, agrupa duplicados e escolhe o melhor de cada grupo. |
| 3–4 | `photo-develop` | Agrupa por luz e sincroniza o balanço de brancos, a exposição, a cor e a curva em cada grupo. |
| 5 | `photo-develop` | Ajusta a curva tonal e a redução de ruído por fotografia, dentro dos limites do grupo. |
| 6 | `photo-compose` | Endireita e recorta só com confiança; nos casos incertos mantém o original. |
| 7–8 | `photo-render`, `photo-export` | A redução de ruído e a nitidez seguem o ISO. A saída é JPEG sRGB com qualidade 92. |
| 9 | `photo-export` | A entrega fica em `Export/` com nomes estáveis e um manifesto. |

## Lacunas encontradas e corrigidas

Uma sessão de palco (Sony A7 III, exposição manual a 1/100 s, f/8 e ISO 640) mostrou o problema:

- **Balanço de brancos.** O valor da câmara variava entre cerca de 3300 K e 5600 K sob a mesma luz. A revelação copiava cada JPEG da câmara e deixava o XMP em "As Shot", por isso a entrega alternava entre fotografias cinzentas e amarelas.
- **Exposição.** Fotografias iguais recebiam correções diferentes (de 0,0 a 0,6 EV). O agrupamento usava intervalos de 5 minutos e o brilho do JPEG, o que separava a mesma cena, e só aproximava 30% da mediana.
- **Ajuste de brancos.** A opção `--wb-trim` escrevia uma diferença de Kelvin num campo que o Camera Raw e o LightCraft leem como valor absoluto.

`photo-develop` passou a fazer o passo 4. Agrupa por pausa no disparo e por exposição captada (tempo, abertura e ISO) e aplica a cada grupo um balanço de brancos absoluto. Esse valor é a mediana dos valores "como disparado". Equaliza também a luz final (EV captado + `Exposure2012`), usa a mesma saturação e aproxima a curva 60% da mediana do grupo. O `--wb-trim` só é aplicado sobre esse valor absoluto. Usa `--no-scene-wb` para voltar ao comportamento anterior.

Numa segunda ronda, a revisão visual mostrou mais dois problemas, que também foram corrigidos:

- **Fotografias escuras.** A sincronização igualava a exposição física. Por isso, anulava o levantamento das fotografias largas com público escuro, e as fotografias do salão ficavam com sombras fechadas. Agora sincroniza o brilho do palco ou do sujeito e aplica um mínimo por grupo. Também abre as sombras e protege as zonas queimadas.
- **Linhas de referência.** Inclinações de 1 a 2° com o horizonte bem detetado ficavam por corrigir, porque a melhoria de composição era "pequena". Agora uma inclinação confirmada pelas linhas é sempre corrigida. Os recortes que cortam o ecrã do topo mantêm a proporção 3:2 em vez de criarem faixas panorâmicas.

Numa terceira ronda, mais dois problemas foram corrigidos:

- **Foco no sujeito.** A triagem media a nitidez da imagem inteira. Uma fotografia com as plantas nítidas e o orador desfocado passava. Agora mede o foco nas pessoas e troca ou retira as fotografias desfocadas.
- **Fotografias ao alto.** A composição analisava os RAW verticais deitados, porque a rotação era aplicada duas vezes. Agora são analisados na posição certa.
- **Enquadramento semântico.** As fotografias de palco mantinham as nucas da assistência em baixo e o ecrã em cima. Agora o recorte segue as pessoas no palco e mantém a proporção.

## Lacunas ainda em aberto

- A triagem ainda pode manter duas ou três imagens quase iguais do mesmo momento quando os grupos de duplicados ficam separados.
- A entrega mantém os nomes da câmara (`DSC08808.jpg`). Não há ainda renomeação por data e sequência nem metadados de autoria.
- O motor integrado só aproxima o balanço de brancos "Custom". Confirma em `photo-render/summary.json` que `images[].renderer` é o LightCraft quando o balanço de brancos foi sincronizado.
