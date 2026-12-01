# semantic.json contract

photo-compose computes all geometry. The semantic file only supplies *meaning*.
It is optional; without it, composition runs on CV evidence alone.

## Shape

```json
{
  "per_stem": {
    "<stem>": {
      "scene": "portrait | group | landscape | architecture | street | object | macro | other",
      "intentional_tilt": false,
      "symmetry": true,
      "orientation": 6,
      "focal_elements": [
        {"id": "subject", "type": "person | person_face | animal | object | architecture | region",
         "subtype": "bride", "box": [l,t,r,b], "score": 0.9,
         "gaze": [0.8, 0.1], "moving": false, "protect": true, "note": "..."}
      ],
      "protected_regions": [[l,t,r,b], ...],
      "confidence": 0.8,
      "needs_manual_review": false,
      "notes": "leave room in front of the subject"
    }
  }
}
```

A flat `{"<stem>": {...}}` map (without `per_stem`) is also accepted.

## Field effects

| field | effect |
|---|---|
| `scene` | recorded in the manifest; informs downstream/brand review, not geometry |
| `intentional_tilt` | disables auto-straighten for that photo |
| `symmetry` | raises the weight of centred/symmetrical framing in scoring |
| `orientation` | overrides the EXIF orientation code (rare; e.g. broken metadata) |
| `focal_elements` | added to CV focal elements; `protect: true` forbids slicing; `gaze` feeds gaze-space; `moving` feeds movement-space |
| `protected_regions` | hard constraints: the crop must contain them |
| `confidence` | blended 50/50 with the CV confidence |
| `needs_manual_review` | forces the review flag |
| `notes` | copied into the record for whoever reviews |

## Rules

- `box` is normalized `[left, top, right, bottom]` in the **oriented** frame
  (the same frame as `previews/*_before.jpg`).
- Boxes are validated and clamped; malformed boxes are ignored, not guessed.
- A semantic focal element with `protect: true` that does not fit inside the
  black-free region forces a smaller angle or a review flag — photo-compose
  never silently drops it.
- Semantics **cannot** set `rotation_deg` or `crop_normalized`.

## Example: portrait with gaze space

```json
{ "per_stem": { "DSC01234": {
  "scene": "portrait",
  "symmetry": false,
  "focal_elements": [
    {"type": "person_face", "box": [0.33, 0.15, 0.50, 0.40], "score": 0.95,
     "gaze": [0.95, -0.05], "protect": true}
  ],
  "protected_regions": [[0.28, 0.10, 0.58, 0.98]],
  "confidence": 0.85,
  "notes": "subject looks right; keep space on the right"
}}}
```

## Example: deliberate Dutch angle

```json
{ "per_stem": { "DSC09999": { "intentional_tilt": true, "scene": "street",
  "confidence": 0.9, "notes": "deliberate 8° tilt, do not level" } } }
```
