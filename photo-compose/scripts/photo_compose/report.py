"""Interactive standalone HTML report.

Before/after comparison, crop-bounds overlay, alternatives, confidence filter,
accept/reject/adjust persisting decisions. Serverless + localStorage + download;
with `photo-compose serve`, decisions are POSTed to the server and persisted to
`compose-decisions.json`. Apply with `photo-compose apply-decisions`.
"""
from __future__ import annotations

import html
import json
import os
from typing import List

DECISIONS_FILENAME = "compose-decisions.json"


def _esc(s) -> str:
    return html.escape(str(s), quote=True)


def build_report(out_dir: str, records: List[dict], meta: dict) -> str:
    cards = []
    for r in records:
        stem = r["stem"]
        cn = r["crop_normalized"]
        alts = "".join(
            f'<li data-score="{a.get("score",{}).get("total",0) if a.get("score") else 0}">'
            f'<code>{_esc(a["id"])}</code> angle={a["angle_deg"]} '
            f'crop=({a["crop_normalized"]["left"]},{a["crop_normalized"]["top"]},'
            f'{a["crop_normalized"]["right"]},{a["crop_normalized"]["bottom"]}) '
            f'score={a["score"]["total"] if a.get("score") else "—"}'
            + (" <b>✓</b>" if a.get("selected") else "") + "</li>"
            for a in r.get("alternatives", []))
        focal = "".join(
            f'<li>{_esc(f["type"])} {_esc(f.get("subtype",""))} '
            f'score={f["score"]} box={f["box"]}'
            + (" gaze=" + str(f["gaze"]) if f.get("gaze") else "") + "</li>"
            for f in r.get("focal_elements", []))
        before = f'previews/{_esc(stem)}_before.jpg'
        after = f'previews/{_esc(stem)}_after.jpg'
        overlay = f'previews/{_esc(stem)}_overlay.jpg'
        cards.append(f"""
<article class="photo" data-stem="{_esc(stem)}" data-confidence="{r['confidence']}"
  data-changed="{str(r['changed']).lower()}" data-review="{str(r['needs_manual_review']).lower()}"
  data-scene="{_esc(r['scene'])}">
  <h2>{_esc(stem)} <span class="badge">{_esc(r['scene'])}</span>
      <span class="conf">conf {r['confidence']:.2f}</span>
      {'<span class="review">REVISAR</span>' if r['needs_manual_review'] else ''}</h2>
  <p class="muted">{_esc(r['original_path'])}</p>
  <div class="compare">
    <figure><img loading="lazy" class="before" src="{before}"><figcaption>antes (orient. EXIF {r['orientation']['code']})</figcaption></figure>
    <figure><img loading="lazy" class="after" src="{after}"><figcaption>depois</figcaption></figure>
    <figure><img loading="lazy" class="overlay" src="{overlay}"><figcaption>overlay recorte/linhas</figcaption></figure>
  </div>
  <p class="muted">angle={r['rotation_deg']}° · crop L{cn['left']} T{cn['top']} R{cn['right']} B{cn['bottom']}
     · {r['aspect_ratio']} · {r['output_resolution']['width']}×{r['output_resolution']['height']}
     · keep {r['crop_area_fraction']} · score {r['before_score']}→{r['after_score']} (+{r['improvement']})</p>
  <p class="rationale">{_esc(r['rationale'])}</p>
  <details><summary>Elementos focais</summary><ul>{focal or '<li>—</li>'}</ul></details>
  <details><summary>Alternativas ({len(r.get('alternatives',[]))})</summary><ul class="alts">{alts}</ul></details>
  <div class="decision" data-stem="{_esc(stem)}">
    <button class="accept">Aceitar</button><button class="reject">Rejeitar</button>
    <button class="adjustToggle">Ajustar</button>
    <span class="adjust" hidden>
      angle <input type="number" step="0.1" class="aAngle" value="{r['rotation_deg']}">
      L<input type="number" step="0.01" class="aL" value="{cn['left']}" min="0" max="1">
      T<input type="number" step="0.01" class="aT" value="{cn['top']}" min="0" max="1">
      R<input type="number" step="0.01" class="aR" value="{cn['right']}" min="0" max="1">
      B<input type="number" step="0.01" class="aB" value="{cn['bottom']}" min="0" max="1">
      <button class="saveAdjust">Guardar ajuste</button>
    </span>
    <span class="state muted"></span>
  </div>
</article>""")

    page = f"""<!doctype html><html lang="pt"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>photo-compose</title>
<style>
 body{{font:15px system-ui;background:#17191c;color:#eee;margin:24px}}
 h1{{margin-bottom:4px}} .muted{{color:#aaa}} .badge{{background:#2b3a55;color:#cfe;padding:2px 8px;border-radius:6px;font-size:12px}}
 .conf{{color:#9fb}} .review{{background:#a33;color:#fff;padding:2px 8px;border-radius:6px;font-size:12px}}
 .photo{{padding:14px;background:#222;border-radius:8px;margin:14px 0;overflow-wrap:anywhere}}
 .compare{{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}}
 .compare img{{width:100%;background:#111;border-radius:4px}} figcaption{{color:#aaa;font-size:12px}}
 .rationale{{color:#dde}} button{{margin:4px;padding:6px 10px;cursor:pointer}} .adjust input{{width:64px}}
 .decision{{margin-top:8px}} .notice{{padding:10px;border:1px solid #555;border-radius:8px;background:#1e2126;margin:10px 0}}
 #controls{{position:sticky;top:0;background:#17191c;padding:8px 0;z-index:5}}
</style>
<h1>photo-compose — composição inteligente</h1>
<p class="muted">{len(records)} fotos · {meta.get('changed',0)} alteradas · {meta.get('needs_review',0)} a revisar ·
 pipeline photo-cull → photo-compose → photo-develop → photo-export</p>
<div class="notice">{_esc(meta.get('honesty',''))}</div>
<div id="controls">
  <label>Confiança mínima <input type="range" id="conf" min="0" max="1" step="0.05" value="0"> <span id="confVal">0</span></label>
  <label><input type="checkbox" id="onlyReview"> só a revisar</label>
  <label><input type="checkbox" id="onlyChanged"> só alteradas</label>
  <button id="exportBtn">Exportar decisões ({_esc(DECISIONS_FILENAME)})</button>
  <span id="saved" class="muted"></span>
</div>
<section id="list">{''.join(cards)}</section>
<script>
const KEY='photo-compose-decisions';
let decisions=JSON.parse(localStorage.getItem(KEY)||'{{}}');
function setState(el,txt){{el.querySelector('.state').textContent=txt;}}
function persist(stem,obj){{
  decisions[stem]=Object.assign(decisions[stem]||{{}},obj,{{stem:stem,ts:new Date().toISOString()}});
  localStorage.setItem(KEY,JSON.stringify(decisions));
  fetch('/decision',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(decisions[stem])}}).catch(()=>{{}});
  document.getElementById('saved').textContent='decisões guardadas localmente';
}}
document.querySelectorAll('.decision').forEach(d=>{{
  const stem=d.dataset.stem, card=d.closest('.photo');
  d.querySelector('.accept').onclick=()=>{{persist(stem,{{decision:'accept'}});setState(d,'✓ aceite');}};
  d.querySelector('.reject').onclick=()=>{{persist(stem,{{decision:'reject'}});setState(d,'✗ rejeitada');}};
  d.querySelector('.adjustToggle').onclick=()=>{{d.querySelector('.adjust').hidden=!d.querySelector('.adjust').hidden;}};
  d.querySelector('.saveAdjust').onclick=()=>{{persist(stem,{{decision:'adjust',
    angle_deg:parseFloat(d.querySelector('.aAngle').value),
    crop:{{left:parseFloat(d.querySelector('.aL').value),top:parseFloat(d.querySelector('.aT').value),
           right:parseFloat(d.querySelector('.aR').value),bottom:parseFloat(d.querySelector('.aB').value)}}}});
    setState(d,'✎ ajuste guardado');}};
}});
function applyFilter(){{
  const minc=parseFloat(document.getElementById('conf').value);
  const onlyReview=document.getElementById('onlyReview').checked;
  const onlyChanged=document.getElementById('onlyChanged').checked;
  document.getElementById('confVal').textContent=minc.toFixed(2);
  document.querySelectorAll('.photo').forEach(c=>{{
    const ok=parseFloat(c.dataset.confidence)>=minc
      &&(!onlyReview||c.dataset.review==='true')&&(!onlyChanged||c.dataset.changed==='true');
    c.hidden=!ok;
  }});
}}
['conf','onlyReview','onlyChanged'].forEach(id=>document.getElementById(id).addEventListener('input',applyFilter));
document.getElementById('exportBtn').onclick=()=>{{
  const blob=new Blob([JSON.stringify({{schema_version:1,tool:'photo-compose',decisions:Object.values(decisions)}},null,2)],{{type:'application/json'}});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='{_esc(DECISIONS_FILENAME)}';a.click();
}};
applyFilter();
</script></html>"""
    dest = os.path.join(out_dir, "compose-report.html")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(page)
    return dest
