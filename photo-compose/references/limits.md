# photo-compose — known limits and how to verify

## Deliberately not claimed

| claim | reality |
|---|---|
| "perfect composition" | heuristic score; a good photo is not forced into thirds |
| "understands the subject" | CV saliency ≠ semantics; use `semantic.json` |
| "detects pose / limbs / motion" | no pose model bundled; `moving` comes from semantics |
| "catches every face" | MediaPipe + Haar; profile/small faces can be missed |
| Lightroom / Capture One pixel parity | not claimed; photo-render is the renderer |
| full-batch claim in `--sample` mode | sample is "first N keepers", not the batch |

## Known failure modes

1. **Horizon on curved/hilly landscapes** — line detection may see no horizon or
   follow a ridge. Mitigation: `horizon_confidence` gate (0.25) and
   `--min-improvement`; the candidate loses unless it clearly scores better.
2. **Strong one-point perspective** — verticals converge; a small straighten can
   look worse. photo-compose does not attempt keystone correction (that would
   need a projective warp, out of scope for XMP `CropAngle`).
3. **Deliberate tilt** — without `intentional_tilt`/`--preserve-tilt` it may be
   levelled. Always set it for artistic tilts.
4. **Very dark/bright frames** — the black-fill metric is measured *relative to
   the source*, so naturally dark borders are not mistaken for rotation fill.
5. **Tiny crops** — when a subject sits at an extreme corner, avoiding black
   corners forces a large crop; below `--min-keep`/`--min-crop-area` the photo is
   flagged for review instead.
6. **EXIF-less scans** — orientation defaults to 1; use `semantic.orientation`.

## How to check a run

- `black_rotation_fill` must be ~0 for every straightened photo.
- `partial_cropped_elements` must be empty (or the photo is flagged).
- `output_resolution` × `crop_area_fraction` should stay usable.
- `needs_manual_review` lists everything uncertain; open the report.

## Reproducing the checks

```powershell
cd "$env:USERPROFILE\.config\opencode\skills\photo-compose"
python -m unittest discover -s tests -v
```

The suite asserts, among others:

- `test_black_corners.py::test_analyze_photo_no_black_corners_when_straightened`
- `test_interop.py::test_output_resolution_matches_actual_fullres` (predicted == rendered)
- `test_originals.py::test_source_bytes_unchanged_and_no_adjacent_writes`
- `test_xmp_merge.py::test_preserve_tonal_and_override_geometry`
- `test_e2e.py` (synthetic chain through photo-cull → export)
