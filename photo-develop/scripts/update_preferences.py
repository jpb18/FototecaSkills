#!/usr/bin/env python3
"""Safely import explicit photographer feedback into a persistent style profile.

Acceptance rule: nothing is learned from an image. Only an explicit human
decision (approved_settings vs suggested_settings) becomes a delta, and only
bounded deltas are stored.

With enough approved edits the profile carries a ridge regression over frame
features (ISO, luminance, clipping) so the learned nudge is conditional on the
kind of frame instead of a single global average. With too little history it
falls back to the mean delta, and says so.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pipeline import style  # noqa: E402

KEYS = set(style.KEYS)

DEFAULT = {
    "schema_version": 2,
    "description": "Neutral baseline; learned only from explicit user-approved edits.",
    "learned_adjustments": {k: 0.0 for k in style.KEYS},
    "regression": None,
    "feedback_counts": {"keep": 0, "reject": 0, "approved_edits": 0},
    "preferences": {"white_balance": "as-shot", "look": "natural",
                    "crop": "no automatic crop", "curve_strength": 1.0},
    "processed_feedback_ids": [],
    "feedback_history": []
}


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--feedback', required=True, type=Path,
                   help='JSON array of explicit decisions/approved settings')
    p.add_argument('--profile', required=True, type=Path,
                   help='persistent profile JSON to update')
    a = p.parse_args()

    data = json.loads(a.feedback.read_text(encoding='utf-8'))
    if not isinstance(data, list):
        raise SystemExit('feedback must be a JSON array')

    profile = json.loads(json.dumps(DEFAULT))
    if a.profile.exists():
        profile.update(json.loads(a.profile.read_text(encoding='utf-8')))
    profile.setdefault('learned_adjustments', {})
    profile.setdefault('feedback_counts', {})
    profile.setdefault('preferences', {})
    profile.setdefault('feedback_history', [])
    profile.setdefault('regression', None)

    processed = set(profile.get('processed_feedback_ids', []))
    rows = []          # (feature_vector, {key: delta})
    imported = 0

    for item in data:
        if not isinstance(item, dict):
            continue
        stable = json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        fid = str(item.get('id') or hashlib.sha256(stable.encode()).hexdigest())
        if fid in processed:
            continue
        action = str(item.get('selection', '')).lower()
        if action in ('keep', 'reject'):
            profile['feedback_counts'][action] = profile['feedback_counts'].get(action, 0) + 1

        approved = item.get('approved_settings')
        baseline = item.get('suggested_settings')
        approved = approved if isinstance(approved, dict) else {}
        baseline = baseline if isinstance(baseline, dict) else {}
        delta = {}
        for key in KEYS:
            av, bv = approved.get(key), baseline.get(key)
            if isinstance(av, (int, float)) and isinstance(bv, (int, float)):
                delta[key] = float(av) - float(bv)
        if delta:
            # frame features: prefer the record the caller attached, else the
            # metrics embedded in the feedback item
            record = item.get('record') if isinstance(item.get('record'), dict) else {}
            if not record.get('metrics') and isinstance(item.get('metrics'), dict):
                record = {**record, 'metrics': item['metrics']}
            if not record.get('exif') and isinstance(item.get('exif'), dict):
                record = {**record, 'exif': item['exif']}
            rows.append((style.feature_vector(record), delta))

        preferences = item.get('preferences')
        if isinstance(preferences, dict):
            for k, v in preferences.items():
                if k in ('white_balance', 'look', 'crop') and isinstance(v, str):
                    profile['preferences'][k] = v[:120]
                if k == 'curve_strength' and isinstance(v, (int, float)):
                    profile['preferences'][k] = max(0.0, min(1.0, float(v)))

        profile['feedback_history'].append({
            'id': fid,
            'file': str(item.get('file', ''))[:260],
            'selection': action if action in ('keep', 'reject') else None,
            'reason': str(item.get('reason', ''))[:500],
            'approved_settings': {k: v for k, v in approved.items()
                                  if k in KEYS and isinstance(v, (int, float))},
            'preferences': {k: v for k, v in (preferences or {}).items()
                            if k in ('white_balance', 'look', 'crop') and isinstance(v, str)},
        })
        processed.add(fid)
        imported += 1

    if rows:
        profile['learned_adjustments'] = style.mean_deltas(rows)
        model = style.fit_ridge(rows)
        profile['regression'] = model
        profile['feedback_counts']['approved_edits'] = (
            profile['feedback_counts'].get('approved_edits', 0) + len(rows))
        profile['model'] = {
            "records": len(rows),
            "mode": "ridge regression on frame features" if model else "mean delta",
            "reason": ("enough approved edits to fit per-frame deltas"
                       if model else f"fewer than {style.MIN_ROWS_FOR_REGRESSION} approved edits"),
        }

    profile['processed_feedback_ids'] = sorted(processed)
    a.profile.parent.mkdir(parents=True, exist_ok=True)
    a.profile.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({
        'feedback_rows_imported': imported,
        'approved_setting_examples': len(rows),
        'feedback_counts': profile['feedback_counts'],
        'learned_adjustments': profile['learned_adjustments'],
        'model': profile.get('model'),
        'profile': str(a.profile)},
        ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
