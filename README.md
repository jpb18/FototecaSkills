# Fototeca Skills

Five agent skills for an unattended, local photography pipeline. The default order is cull → develop → compose → render → export. Processing runs offline on CPU and preserves the originals.

```powershell
python photo-export/scripts/run_pipeline.py --source "C:\path\to\session" --recursive
```

The pipeline handles JPEG and Sony ARW, with or without a matching camera JPEG. It keeps the original framing for uncertain crops and copies only successful renders from the current run. Use a new `--export-dir` to deliver a revised set alongside previous deliveries.

Automatic editing syncs each lighting setup the way a photographer would (one white balance and one brightness per light), compares close frames even when the light changes, uses better-lit comparable frames to guide tonal corrections, and reduces colour noise before export. Composition can trim a clearly defined graphic at the top edge when the subjects have room, with a conservative fallback to the original framing.

| # | Skill | What it does |
|---|-------|--------------|
| 1 | [`photo-cull`](photo-cull/SKILL.md) | Pre-cull a batch (JPG/ARW): detects defocus, motion blur, over/under-exposure, LED banding and closed eyes, classifies each frame MANTER / REVISAR / REJEITAR / INDETERMINADO, groups duplicates and picks the best of each group, and produces a group-centred HTML report. |
| 2 | [`photo-compose`](photo-compose/SKILL.md) | Deterministic geometry on the cull keepers: horizon/level, verticals/perspective, saliency, focal elements, face gaze and movement space. Proposes and ranks rotation + smart-crop candidates and writes Camera Raw geometry XMP (straighten, crop, orientation) plus an accept/reject/adjust report. |
| 3 | [`photo-develop`](photo-develop/SKILL.md) | Sony ARW develop: exposure, white balance, tone with a per-frame tone curve, previews, Lightroom/Camera Raw XMP and a session report. Reuses `photo-cull` `scores.json` instead of re-running pre-cull. |
| 4 | [`photo-render`](photo-render/SKILL.md) | Deterministic renderer: applies the edits already present in matching `*.xmp` sidecars to the RAW (or supported image) and writes finished sRGB JPEG/TIFF/PNG. Reports applied vs unsupported fields honestly. |
| 5 | [`photo-export`](photo-export/SKILL.md) | Runs the four processing stages and copies finished sRGB images into `<source>/Export`. Collision-safe names, stable order and an `export-summary.json` manifest. |

Start with [photo-export](photo-export/SKILL.md) for a complete session. Open an individual skill only when the task stops at that stage. Each `SKILL.md` has the default command and the files that confirm completion. Optional modes and troubleshooting are linked from the relevant skill.

## Install

Copy the skill folders into your skills directory so an agent can load them:

```powershell
# Windows (OpenCode default)
Copy-Item -Recurse photo-* "$env:USERPROFILE\.config\opencode\skills\"
```

```bash
# macOS / Linux
cp -r photo-* ~/.config/opencode/skills/
```

Set `$SkillDir` in the PowerShell examples to the folder containing the selected `SKILL.md`. This works from either the checkout or an installed copy.

## Requirements

- Python 3.10+ (developed and tested on 3.14)
- Packages: `numpy`, `opencv-python` (`cv2`), `Pillow` (`PIL`), `rawpy`, `exifread`, `mediapipe`, `onnxruntime`
- Optional: Adobe Lightroom / Camera Raw to consume the generated XMP; a LightCraft CLI backend if present is used by `photo-render`

```powershell
python -m pip install -r requirements.txt
```

## Bundled model files

These binary assets ship with the skills so nothing is downloaded at runtime:

| File | Size | Used by |
|------|------|---------|
| `photo-develop/scripts/models/focalnet.onnx` | ~19 MB | `photo-develop` saliency/focal analysis |
| `photo-develop/scripts/models/*` (others) | small | `photo-develop` |
| `photo-cull/scripts/models/face_landmarker.task` | ~3.6 MB | `photo-cull` / `photo-compose` closed-eye and gaze detection |
| `photo-cull/scripts/models/ocec_s.onnx` | small | `photo-cull` saliency |

All are under GitHub's 100 MB per-file limit. If the repository grows, `*.onnx` / `*.task` are the files to move to Git LFS.

## Tests

```powershell
python -m unittest discover -s photo-render\scripts\tests -v
python -m unittest discover -s photo-export\tests -v
```

`photo-export\tests\test_e2e_real.py` uses a local Sony RAW when `FOTOTECA_TEST_ARW` points to a sample outside the repository. See [the privacy rules](AGENTS.md) before adding test data or evidence.

## Licence and credits

No licence is included yet — add one before publishing if the code is meant to be reused. Bundled models keep their upstream terms (`face_landmarker.task` from MediaPipe, `onnxruntime` saliency models).
