# photo-compose manifest schema

`compose-manifest.json` (top level):

```json
{
  "schema_version": 1,
  "tool": "photo-compose",
  "schema": { "<field>": "<meaning>" },
  "meta": { "source", "cull", "keepers", "analyzed", "errors",
            "changed", "needs_review", "params", "honesty",
            "composition_heuristics_note" },
  "records": [ ...photo records... ],
  "errors": [ {"stem", "error"} ],
  "artifacts": { "<stem>": {"before","after","overlay","xmp","xmp_merged"} },
  "honesty": "..."
}
```

## Photo record

| field | type | meaning |
|---|---|---|
| `id` / `stem` | str | basename without extension |
| `original_path` | str | absolute source path (read-only) |
| `cull_file`, `cull_category`, `cull_score` | | reused from `scores.json` |
| `orientation` | obj | `code` (1–8), `name`, `applied`, `source_size`, `oriented_size` |
| `scene` | str | `portrait` / `group` / `landscape_or_minimal` / `object_or_scene` / semantic override |
| `geometry_references` | obj | `horizon_tilt_deg`, `horizon_confidence`, `vertical_tilt_deg`, `vertical_confidence`, `perspective_skew_deg`, `symmetry_vertical`, `symmetry_horizontal`, `n_horizontal_lines`, `n_vertical_lines` |
| `saliency` | obj | `center_of_mass` `[x,y]`, `negative_space`, `salient_area_fraction`, `edge_clutter_border`, `focal_region_count` |
| `focal_elements` | list | `{id,type,subtype,box[4],score,source,gaze,moving,protect,note,extra}` |
| `cull_face_signal` | obj | `n_faces`, `avg_ear`, `eye_state`, per-face summary (reused, not recomputed) |
| `rotation_deg` | float | applied clockwise rotation (`crs:CropAngle`) |
| `crop_angle_deg` | float | same value, explicit name |
| `crop_normalized` | obj | `{left,top,right,bottom,order}` in the straightened frame |
| `coordinate_system` | obj | origin, axes, units, `crop_applied_after_straighten`, `matches` |
| `transform_order` | list | `["orientation","straighten","crop","downscale"]` |
| `aspect_ratio` | float | output width/height |
| `output_orientation` | str | `landscape` / `portrait` / `square` |
| `output_resolution` | obj | `{width,height}` before any downscale |
| `source_oriented_resolution` | obj | after orientation |
| `crop_area_fraction` | float | kept area relative to the oriented frame |
| `before_score` / `after_score` | float | composition score original / selected |
| `score_before` / `score_after` | obj | `{total, subscores{...}, notes[], focal_primary_box}` |
| `improvement` | float | `after_score - before_score` |
| `confidence` | float | 0..1 (blend of horizon, focal and saliency evidence + semantic) |
| `rationale` | str | human-readable decision |
| `alternatives` | list | every candidate with geometry + score + `selected` |
| `selected_candidate` | str | candidate id (`original` when unchanged) |
| `changed` | bool | selected ≠ original |
| `black_rotation_fill` | float | measured black fill above source (should be ~0) |
| `needs_manual_review` | bool | low confidence, sliced protected region, borderline tilt/improvement, low resolution, black fill |
| `partial_cropped_elements` | list | protected element ids not fully inside the crop |
| `semantic` | obj | the semantic block used for this photo |
| `composition_heuristics_note` | str | reminder that rules are heuristics |
| `non_destructive` / `reversible` | bool | always true |
| `cached` | bool | served from `.state.json` |

## Candidate

```json
{ "id": "crop_keep_straight", "kind": "straighten+crop", "angle_deg": 1.2733,
  "aspect": "keep", "crop_normalized": {...}, "output_resolution": {...},
  "aspect_ratio": 1.4891, "crop_area_fraction": 0.8788,
  "score": { "total": 0.63, "subscores": {...}, "notes": [] },
  "selected": true, "notes": [] }
```

Candidate ids: `original`, `straighten`, `straighten_safe`, `crop_<aspect>`,
`crop_<aspect>_straight`.

## Score subscores

`thirds`, `balance`, `symmetry`, `level`, `framing`, `gaze_space`,
`movement_space`, `negative_space`, `context`, `resolution`, `focus`,
`distraction` — each 0..1, weighted; see `scoring.py` `WEIGHTS`.
