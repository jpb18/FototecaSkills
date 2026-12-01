# photo-compose — workflow and integration

## 1. Where it sits

```
cull → develop → compose → render → export
```

`photo-export` runs the full sequence. Standalone `compose` needs only
`scores.json` from culling. Pass `--merged-develop` to combine its geometry
with existing tone and colour adjustments.

## Levelling and aspect ratio in automatic mode

A tilt that the reference lines agree on is always levelled, whatever the composition score says. The horizon or stage edge must be at least 0.85 confident, and the verticals, if they are confident too, must agree within 1.5°. The chosen framing is rotated and kept inside the black-free region (`levelled`, `level_tilt_deg` in the manifest). A crop that trims a graphic at the top edge keeps the frame's aspect ratio. If keeping that ratio would cut a protected subject, the crop is dropped and the original framing is kept.

## Stage framing in automatic mode

For stage and event shots, automatic mode also proposes a `stage_frame` crop, as an event photographer would. The people on stage come from the shared saliency model (`focalnet.onnx`), the face boxes and tall figures that stand out from a plain stage wall. The crop ends above the audience, a dark band of heads rising from the bottom edge, and below the LED screen when there is room. It keeps the frame's aspect ratio, or 16:9 for a landscape frame whose people are too spread out. There is no crop when no audience band is found, when the dark area is the subject (a hall full of people), or when the crop would cut a protected face. Faint salient regions that stand at the same height as the other heads count as people too, so a person the model is unsure about is never cut. When levelling would shrink the stage crop into a person at the edge, the original framing is levelled instead. See `scripts/photo_compose/framing.py`.

Portrait RAW files arrive upright from LibRaw, so the analysis no longer rotates them a second time (`orientation.load_oriented`).

## 2. Manual flow

```powershell
$S   = "C:\Photos\Example Session"
$PC  = "$env:USERPROFILE\.config\opencode\skills\photo-compose\scripts\run_pipeline.py"
$py  = "python"

# cull (reuse the report only if it is from the same session)
& $py "$env:USERPROFILE\.config\opencode\skills\photo-cull\scripts\run_pipeline.py" `
  --source $S --output "$S\pre-cull-report" --recursive

# compose
& $py $PC compose --source $S --cull "$S\pre-cull-report" --output "$S\photo-compose" `
  --workers 4

# optional: deliberate tilt / intentional composition
& $py $PC compose --source $S --cull "$S\pre-cull-report" --output "$S\photo-compose" --preserve-tilt

# review
Start-Process "$S\photo-compose\compose-report.html"
```

## 3. Review loop

Two equivalent paths:

**Static report** — open `compose-report.html`, filter by confidence, accept /
reject / adjust each photo, then click *Exportar decisões* and save as
`compose-decisions.json` inside `photo-compose/`.

**Server** — `serve --output <dir>` then open
`http://127.0.0.1:8765/compose-report.html`; each button persists straight into
`compose-decisions.json`.

Apply either decisions file:

```powershell
& $py $PC apply-decisions --output "$S\photo-compose" `
  --decisions "$S\photo-compose\compose-decisions.json"
```

Semantics of a decision:

| decision | result |
|---|---|
| `accept` | keeps the proposed geometry |
| `reject` | identity geometry (no crop, angle 0), i.e. original framing |
| `adjust` | explicit `angle_deg` + normalized `crop` override |

`apply-decisions` never edits the manifest; it writes `applied/`.

## 4. Multimodal pass

1. `compose` (no `--semantic`) → previews + `semantic-template.json`.
2. A multimodal agent inspects `previews/*_before.jpg` (+ `_overlay.jpg`) and
   fills `semantic.json` (see `semantics.md`).
3. `compose --semantic semantic.json` → recomputes only affected photos
   (cache key includes the semantic block) and re-ranks with the semantic
   input.

Rules: semantics may add focal elements / protected regions / scene / intent /
confidence / review flags. Semantics **cannot** set crop numbers; those stay
computed.

## 5. Merge into develop + render

```powershell
# after photo-develop produced $S\photo-ai\xmp
& $py $PC merge --compose-xmp "$S\photo-compose\xmp" `
  --develop "$S\photo-ai\xmp" --output "$S\xmp-merged"

# render/export with the merged XMP (photo-export owns Export/)
& $py "$env:USERPROFILE\.config\opencode\skills\photo-export\scripts\run_pipeline.py" `
  --source $S --cull "$S\pre-cull-report" --no-cull --no-develop `
  --xmp "$S\xmp-merged" --work-dir "$S\..\export-work"
```

Merged XMP keeps every tonal field verbatim and only replaces the geometry
keys (`HasCrop`, `Crop*`, `CropAngle`, `Orientation`).

## 6. Full delivery with custom composition options

Use the `photo-export` default command for a normal end-to-end run. Use the
composition wrapper below when the request needs options such as
`--preserve-tilt` or custom aspect ratios.

```powershell
& $py $PC pipeline --source $S --work "$S\..\session-work" `
  --preserve-tilt --recursive
```

Stages run as sibling CLIs; `pipeline-summary.json` records each command, exit
code and tail. `--no-cull`, `--cull`, `--no-develop`, `--no-export`,
`--no-previews` let you reuse existing artefacts.

## 7. Common flags

| flag | effect |
|---|---|
| `--preserve-tilt` | never auto-straighten |
| `--min-angle-deg` / `--max-angle-deg` | straighten window (default 0.4 / 12) |
| `--min-improvement` | how clear the gain must be to change a photo (default 0.02) |
| `--min-keep` | minimum useful area a crop may keep (default 0.55) |
| `--min-crop-area` | below this a candidate is flagged as context risk (0.30) |
| `--min-output-dim` | below this output is flagged for resolution (600 px) |
| `--allow-aspect-change --aspects 4:5 1:1` | generate alternative aspect crops |
| `--no-faces` | skip face/gaze detection (faster) |
| `--analysis-max-dim` | analysis downscale (default 1200) |
| `--workers` | parallel photos (default ≤4) |
| `--no-resume` / `--force` | ignore cache / recompute |

## 8. Verification you can run

```powershell
cd "$env:USERPROFILE\.config\opencode\skills\photo-compose"
python -m unittest discover -s tests -v
```

Covers: crop clamping/rounding, orientation swapping, black-corner avoidance,
XMP merge preservation, photo-render interop (rendered size == predicted),
original-byte preservation, decisions, and a synthetic end-to-end chain.
