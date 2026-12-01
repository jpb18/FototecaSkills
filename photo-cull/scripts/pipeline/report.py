"""Generate the HTML report (Portuguese) + metadata/scores JSON.

The report is **group-centric**. Photos are clustered into near-duplicate
groups (a "moment" inside a burst/sequence). Each group has a *head* (the best
photo, highest score) and the rest are duplicates of the head.

  * By default only the head of each group is shown, with its thumbnail,
    score, classification and the number of similar photos.
  * Each group can be expanded/collapsed to reveal the remaining photos,
    ordered by score, for visual comparison.
  * Filters: category (applied to the head) + duplicate status (groups with
    duplicates / individual photos). Plus expand-all / collapse-all buttons.
  * Stats: total photos, groups, redundant photos, potential reduction.
"""
from __future__ import annotations

import json
import os
from urllib.parse import quote
from collections import defaultdict
from typing import Dict, Any, List

import cv2

from . import config as C


def _make_thumbs(records: List[Dict[str, Any]]) -> None:
    os.makedirs(C.THUMB_DIR, exist_ok=True)
    for rec in records:
        asset = rec["asset_id"]
        src = (os.path.join(C.OUTPUT_DIR, "proxies", asset + ".jpg")
               if rec["file"].lower().endswith(".arw") else os.path.join(C.SOURCE_DIR, rec["file"]))
        dst = os.path.join(C.THUMB_DIR, asset + ".jpg")
        try:
            img = cv2.imread(src, cv2.IMREAD_COLOR)
            if img is None:
                continue
            h, w = img.shape[:2]
            scale = C.THUMB_WIDTH / w
            small = cv2.resize(img, (C.THUMB_WIDTH, int(round(h * scale))),
                               interpolation=cv2.INTER_AREA)
            cv2.imwrite(dst, small)
        except Exception:
            continue


def _badge(category: str) -> str:
    color = {"KEEP": "#1e7d32", "REVIEW": "#e65100", "REJECT": "#c62828",
             "INDETERMINATE": "#5c6bc0"}.get(category, "#616161")
    label = {"KEEP": "Manter", "REVIEW": "Revisar", "REJECT": "Rejeitar",
             "INDETERMINATE": "Indeterminado"}.get(category, category)
    return f'<span class="badge" style="background:{color};color:#fff;">{label}</span>'


def _fmt(value, label):
    if value is None:
        return f'<div class="metric"><span class="m-label">{label}</span><span class="m-val">—</span></div>'
    return f'<div class="metric"><span class="m-label">{label}</span><span class="m-val">{value}</span></div>'


def _shot_html(rec: Dict[str, Any], similar_count: int = 0) -> str:
    """Render one photo card (head or duplicate)."""
    m = rec.get("metrics", {})
    f = rec.get("face", {})
    exif = rec.get("exif", {})
    date = exif.get("EXIF DateTimeOriginal") or exif.get("EXIF DateTime") or "—"
    score = rec.get("score", 0)
    cat = rec.get("category", "KEEP")
    reasons = rec.get("reasons", [])
    reason_html = "".join(f'<li class="reason">{x}</li>' for x in reasons) if reasons else '<li class="reason ok">Sem problemas detectados</li>'
    eye_state = rec.get("eye_state", "OPEN")
    eye_reason = rec.get("eye_reason", "")
    n_faces = f.get("n_faces", 0)
    ear = f.get("avg_ear")
    ear_str = f"{ear:.4f}" if ear is not None else "—"
    eye_state_label = {"OPEN": "abertos", "CLOSED": "fechados", "INDETERMINATE": "indeterminado"}.get(eye_state, eye_state)
    is_dup = rec.get("is_duplicate", False)
    is_keeper = rec.get("is_keeper", False)
    role_badge = ""
    if is_keeper:
        role_badge = '<span class="role keeper">Melhor</span>'
    elif is_dup:
        role_badge = '<span class="role dup">Duplicata</span>'
    similar_html = f'<span class="dups-count">{similar_count} similares</span>' if similar_count else ''
    return f'''
      <div class="shot" data-cat="{cat}">
        <div class="thumb"><img src="thumbs/{quote(rec['asset_id'])}.jpg" alt="{rec['file']}"></div>
        <div class="info">
          <div class="shot-top">
            <span class="shot-file">{rec['file']}</span>
            <span class="shot-top-right">{_badge(cat)}{role_badge}</span>
          </div>
          <div class="shot-meta">
            <span class="score">Score {score:.1f}</span>
            <span class="date">{date}</span>
            <span class="eye-state">Olhos: {eye_state_label}{f" ({eye_reason})" if eye_reason else ""}</span>
            {similar_html}
          </div>
          <div class="metrics">
            {_fmt(f'{m.get("sharpness",0):.1f}', "Nitidez")}
            {_fmt(f'{m.get("motion",0):.2f}', "Movimento")}
            {_fmt(f'{m.get("hl_clip",0)*100:.1f}%', "Destaque")}
            {_fmt(f'{m.get("sh_clip",0)*100:.1f}%', "Sombra")}
            {_fmt(f'{m.get("banding",0):.2f}', "Banding")}
            {_fmt(f'{m.get("mean_lum",0):.0f}', "Lum")}
            {_fmt(ear_str, "EAR")}
            {_fmt(str(n_faces), "Rostos")}
          </div>
          <ul class="reasons">{reason_html}</ul>
        </div>
      </div>'''


def _group_html(head: Dict[str, Any], rest: List[Dict[str, Any]]) -> str:
    """Render one group card: head always visible, rest hidden until expanded."""
    dup_count = len(rest)
    has_dups = dup_count > 0
    head_cat = head.get("category", "KEEP")
    rest_html = "".join(_shot_html(r) for r in rest)
    return f'''
    <div class="group" data-cat="{head_cat}" data-dups="{'1' if has_dups else '0'}" data-expanded="0">
      <div class="group-head">
        <button class="group-toggle" aria-label="Expandir grupo">▸</button>
        {_shot_html(head, similar_count=dup_count)}
      </div>
      <div class="group-rest" style="display:none;">
        {rest_html}
      </div>
    </div>'''

def build_report(records: List[Dict[str, Any]]) -> str:
    """Build the HTML report from a list of photo records (already scored)."""
    os.makedirs(C.OUTPUT_DIR, exist_ok=True)
    _make_thumbs(records)

    # --- Group records into bursts -> moments (near-duplicate groups) ---
    clusters = defaultdict(list)
    for r in records:
        clusters[tuple(r["cluster"])].append(r)
    sorted_clusters = sorted(clusters.items(), key=lambda kv: kv[0])

    burst_order = sorted({c[0] for c in clusters})
    burst_frames = defaultdict(list)
    for r in records:
        burst_frames[r["burst"]].append(r["frame"])

    group_html: List[str] = []
    for bi in burst_order:
        moments = [(mi, recs) for (b, mi), recs in clusters.items() if b == bi]
        moments.sort(key=lambda x: x[0])
        if not moments:
            continue
        frames = burst_frames.get(bi, [])
        fmin = min(frames) if frames else 0
        fmax = max(frames) if frames else 0
        n_photos = len(frames)
        n_groups = len(moments)
        group_html.append(f'<div class="burst"><div class="burst-head">Sequência {bi+1} &middot; frames {fmin} &ndash; {fmax} &middot; {n_photos} fotos &middot; {n_groups} grupos</div>')
        for mi, recs in moments:
            recs.sort(key=lambda r: r.get("score", 0.0), reverse=True)
            head = next((r for r in recs if r.get("is_keeper")), recs[0])
            rest = [r for r in recs if r is not head]
            group_html.append(_group_html(head, rest))
        group_html.append('</div>')

    # --- Tally ---
    total = len(records)
    counts = {"KEEP": 0, "REVIEW": 0, "REJECT": 0, "INDETERMINATE": 0}
    for r in records:
        counts[r.get("category", "KEEP")] = counts.get(r.get("category", "KEEP"), 0) + 1
    n_groups = len(clusters)
    n_dup = sum(1 for r in records if r["is_duplicate"])
    n_with_dups = sum(1 for recs in clusters.values() if len(recs) > 1)
    n_solo = n_groups - n_with_dups
    n_reduction = total - n_groups

    sharps = [r["metrics"]["sharpness"] for r in records if "metrics" in r]
    sharps_sorted = sorted(sharps)
    p10 = sharps_sorted[int(len(sharps_sorted) * 0.1)] if sharps_sorted else 0
    p50 = sharps_sorted[len(sharps_sorted) // 2] if sharps_sorted else 0
    p90 = sharps_sorted[int(len(sharps_sorted) * 0.9)] if sharps_sorted else 0

    html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pré-culling fotográfico</title>
<style>
  :root {{ --bg:#111318; --fg:#e6e9ef; --muted:#9aa3b2; --card:#181c24; --border:#262c38; --accent:#4f8cff; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; background:var(--bg); color:var(--fg); line-height:1.5; }}
  header {{ padding:20px 24px 8px; }}
  header h1 {{ margin:0 0 4px; font-size:1.4rem; }}
  header p {{ margin:0 0 16px; color:var(--muted); }}
  .summary {{ display:flex; flex-wrap:wrap; gap:12px; padding:0 24px; }}
  .stat {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:12px 16px; min-width:110px; }}
  .stat .n {{ font-size:1.6rem; font-weight:700; }}
  .stat .l {{ color:var(--muted); font-size:0.8rem; }}
  .filters {{ display:flex; gap:10px; padding:16px 24px 8px; flex-wrap:wrap; }}
  .filter-row {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .filters button {{ background:var(--card); color:var(--fg); border:1px solid var(--border); border-radius:8px; padding:6px 12px; cursor:pointer; }}
  .filters button.active {{ background:var(--accent); border-color:var(--accent); color:#fff; }}
  .burst {{ padding:8px 24px; }}
  .burst-head {{ font-weight:700; color:var(--muted); font-size:0.95rem; padding:10px 0 6px; border-bottom:1px solid var(--border); }}
  .group {{ margin-bottom:10px; }}
  .group-head {{ display:flex; gap:10px; align-items:flex-start; }}
  .group-toggle {{ flex:0 0 auto; background:var(--card); color:var(--fg); border:1px solid var(--border); border-radius:8px; width:28px; height:34px; font-size:1rem; cursor:pointer; margin-top:8px; }}
  .shot {{ display:flex; gap:14px; background:var(--card); border:1px solid var(--border); border-radius:10px; padding:10px; }}
  .group-head .shot {{ flex:1; }}
  .thumb {{ flex:0 0 auto; }}
  .thumb img {{ width:200px; height:auto; border-radius:6px; display:block; }}
  .info {{ flex:1; min-width:0; }}
  .shot-top {{ display:flex; justify-content:space-between; align-items:center; gap:10px; }}
  .shot-file {{ font-family:ui-monospace, monospace; font-size:0.85rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
  .shot-top-right {{ display:flex; gap:8px; align-items:center; }}
  .badge {{ font-size:0.75rem; font-weight:700; padding:3px 10px; border-radius:999px; white-space:nowrap; }}
  .role {{ font-size:0.7rem; font-weight:700; padding:2px 8px; border-radius:999px; white-space:nowrap; }}
  .role.keeper {{ background:#1e7d32; color:#fff; }}
  .role.dup {{ background:#37474f; color:#cfd8dc; }}
  .shot-meta {{ display:flex; gap:14px; color:var(--muted); font-size:0.8rem; margin:4px 0 8px; flex-wrap:wrap; }}
  .score {{ color:var(--accent); font-weight:600; }}
  .eye-state {{ color:var(--muted); }}
  .dups-count {{ color:var(--accent); font-weight:600; }}
  .metrics {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(90px, 1fr)); gap:6px; }}
  .metric {{ display:flex; justify-content:space-between; background:#12151b; border-radius:6px; padding:4px 8px; font-size:0.78rem; }}
  .m-label {{ color:var(--muted); }}
  .m-val {{ font-weight:600; font-variant-numeric:tabular-nums; }}
  .reasons {{ list-style:none; margin:8px 0 0; padding:0; }}
  .reasons li {{ font-size:0.8rem; color:var(--muted); margin-bottom:3px; padding-left:16px; position:relative; }}
  .reasons li::before {{ content:"\\2022"; position:absolute; left:0; color:var(--accent); }}
  .reasons li.ok {{ color:#7cb87c; }}
  .group-rest {{ margin-top:8px; }}
  footer {{ padding:20px 24px 40px; color:var(--muted); font-size:0.8rem; }}
  .controls {{ display:flex; gap:8px; padding:4px 24px 12px; }}
  .controls button {{ background:var(--card); color:var(--fg); border:1px solid var(--border); border-radius:8px; padding:6px 12px; cursor:pointer; }}
</style>
</head>
<body>
<header>
  <h1>Pré-culling fotográfico</h1>
  <p>{total} fotos analisadas &middot; {counts['KEEP']} manter &middot; {counts['REVIEW']} revisar &middot; {counts['REJECT']} rejeitar &middot; {counts['INDETERMINATE']} indeterminado &middot; {n_groups} grupos &middot; {n_dup} redundantes &middot; nitidez: p10={p10:.2f}, mediana={p50:.2f}, p90={p90:.2f}</p>
</header>
<div class="summary">
  <div class="stat"><div class="n" style="color:#1e7d32;">{counts['KEEP']}</div><div class="l">Manter</div></div>
  <div class="stat"><div class="n" style="color:#e65100;">{counts['REVIEW']}</div><div class="l">Revisar</div></div>
  <div class="stat"><div class="n" style="color:#c62828;">{counts['REJECT']}</div><div class="l">Rejeitar</div></div>
  <div class="stat"><div class="n" style="color:#5c6bc0;">{counts['INDETERMINATE']}</div><div class="l">Indeterminado</div></div>
</div>
<div class="summary">
  <div class="stat"><div class="n">{total}</div><div class="l">Fotos totais</div></div>
  <div class="stat"><div class="n">{n_groups}</div><div class="l">Grupos</div></div>
  <div class="stat"><div class="n">{n_dup}</div><div class="l">Fotos redundantes</div></div>
  <div class="stat"><div class="n" style="color:var(--accent);">{n_reduction}</div><div class="l">Redução potencial (só {n_groups} grupos para ver)</div></div>
</div>
<div class="filters">
  <div class="filter-row" id="cat-row">
    <button class="active" data-filter="all">Todas ({total})</button>
    <button data-filter="KEEP">Manter ({counts['KEEP']})</button>
    <button data-filter="REVIEW">Revisar ({counts['REVIEW']})</button>
    <button data-filter="REJECT">Rejeitar ({counts['REJECT']})</button>
    <button data-filter="INDETERMINATE">Indeterminado ({counts['INDETERMINATE']})</button>
  </div>
  <div class="filter-row" id="dup-row">
    <button class="active" data-filter="all">Todos os grupos</button>
    <button data-filter="dups">Com duplicados ({n_with_dups})</button>
    <button data-filter="solo">Fotos individuais ({n_solo})</button>
  </div>
</div>
<div class="controls">
  <button id="expand-all">Expandir todos</button>
  <button id="collapse-all">Recolher todos</button>
</div>
{"".join(group_html)}
<footer>
  Métricas calculadas em {C.ANALYSIS_WIDTH}px de largura &middot; detecção de rosto via MediaPipe FaceLandmarker (faces frontais; rostos de perfil podem não ser detectados) &middot; agrupamento por similaridade visual (hash perceptual) dentro de sequências de disparos consecutivos &middot; decisões conservadoras: na dúvida, manter.
</footer>
<script>
  (function() {{
    var catRow = document.querySelectorAll('#cat-row button');
    var dupRow = document.querySelectorAll('#dup-row button');
    var currentCat = 'all';
    var currentDup = 'all';

    function applyFilters() {{
      document.querySelectorAll('.group').forEach(function(g) {{
        var cat = g.dataset.cat;
        var hasDups = g.dataset.dups === '1';
        var okCat = (currentCat === 'all' || currentCat === cat);
        var okDup = (currentDup === 'all') ||
                    (currentDup === 'dups' && hasDups) ||
                    (currentDup === 'solo' && !hasDups);
        g.style.display = (okCat && okDup) ? '' : 'none';
      }});
    }}

    catRow.forEach(function(b) {{
      b.addEventListener('click', function() {{
        catRow.forEach(function(x) {{ x.classList.remove('active'); }});
        b.classList.add('active');
        currentCat = b.dataset.filter;
        applyFilters();
      }});
    }});

    dupRow.forEach(function(b) {{
      b.addEventListener('click', function() {{
        dupRow.forEach(function(x) {{ x.classList.remove('active'); }});
        b.classList.add('active');
        currentDup = b.dataset.filter;
        applyFilters();
      }});
    }});

    document.querySelectorAll('.group-toggle').forEach(function(btn) {{
      btn.addEventListener('click', function() {{
        var group = btn.closest('.group');
        var body = group.querySelector('.group-rest');
        var expanded = group.dataset.expanded === '1';
        if (expanded) {{
          body.style.display = 'none';
          group.dataset.expanded = '0';
          btn.textContent = '▸';
        }} else {{
          body.style.display = '';
          group.dataset.expanded = '1';
          btn.textContent = '▾';
        }}
      }});
    }});

    document.getElementById('expand-all').addEventListener('click', function() {{
      document.querySelectorAll('.group').forEach(function(g) {{
        g.querySelector('.group-rest').style.display = '';
        g.dataset.expanded = '1';
        g.querySelector('.group-toggle').textContent = '▾';
      }});
    }});

    document.getElementById('collapse-all').addEventListener('click', function() {{
      document.querySelectorAll('.group').forEach(function(g) {{
        g.querySelector('.group-rest').style.display = 'none';
        g.dataset.expanded = '0';
        g.querySelector('.group-toggle').textContent = '▸';
      }});
    }});
  }})();
</script>
</body>
</html>"""
    with open(C.REPORT_PATH, "w", encoding="utf-8") as fh:
        fh.write(html)
    return html


def dump_json(records: List[Dict[str, Any]]) -> None:
    with open(C.SCORES_PATH, "w", encoding="utf-8") as fh:
        json.dump(records, fh, indent=1, ensure_ascii=False)

    # Metadata / summary.
    counts = {"KEEP": 0, "REVIEW": 0, "REJECT": 0, "INDETERMINATE": 0}
    for r in records:
        counts[r.get("category", "KEEP")] = counts.get(r.get("category", "KEEP"), 0) + 1
    n_groups = len({tuple(r["cluster"]) for r in records})
    n_dup = sum(1 for r in records if r["is_duplicate"])
    metadata = {
        "source": C.SOURCE_DIR,
        "total": len(records),
        "counts": counts,
        "n_bursts": len({r.get("burst") for r in records}),
        "n_groups": n_groups,
        "n_duplicates": n_dup,
        "n_reduction": len(records) - n_groups,
        "analysis_width": C.ANALYSIS_WIDTH,
        "face_target_width": C.FACE_TARGET_WIDTH,
    }
    with open(C.METADATA_PATH, "w", encoding="utf-8") as fh:
        json.dump(metadata, fh, indent=1, ensure_ascii=False)
