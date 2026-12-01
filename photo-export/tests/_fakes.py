"""Build a fake sibling skills tree for testing chaining/order/errors.

Fake siblings record their argv (append JSON line to $PHOTO_EXPORT_TEST_LOG)
and emit the documented artifacts. Nothing touches the network.
"""
from __future__ import annotations

import json
import os

FAKE_CULL = r'''
import json, os, sys
def arg(n, d=None):
    return sys.argv[sys.argv.index(n)+1] if n in sys.argv and sys.argv.index(n)+1 < len(sys.argv) else d
log = os.environ.get("PHOTO_EXPORT_TEST_LOG")
if log:
    open(log, "a", encoding="utf-8").write(json.dumps({"stage":"cull","argv":sys.argv[1:]})+"\n")
source = arg("--source"); out = arg("--output")
os.makedirs(out, exist_ok=True); os.makedirs(os.path.join(out,"thumbs"), exist_ok=True)
recs = []
if os.environ.get("FAKE_CULL_EMPTY") != "1":
    for n in sorted(os.listdir(source)):
        if n.lower().endswith(".jpg"):
            recs.append({"file": n, "is_keeper": True, "category": "KEEP", "score": 1.0,
                         "cluster": [0,0], "burst": 0, "frame": 0, "reasons": []})
if os.environ.get("FAKE_CULL_MALFORMED") == "1":
    open(os.path.join(out,"scores.json"),"w",encoding="utf-8").write("{not json")
else:
    with open(os.path.join(out,"scores.json"),"w",encoding="utf-8") as f: json.dump(recs, f)
with open(os.path.join(out,"metadata.json"),"w",encoding="utf-8") as f: json.dump({"total": len(recs)}, f)
sys.exit(0)
'''

FAKE_DEVELOP = r'''
import json, os, sys
def arg(n, d=None):
    return sys.argv[sys.argv.index(n)+1] if n in sys.argv and sys.argv.index(n)+1 < len(sys.argv) else d
log = os.environ.get("PHOTO_EXPORT_TEST_LOG")
if log:
    open(log, "a", encoding="utf-8").write(json.dumps({"stage":"develop","argv":sys.argv[1:],
        "adjacent": "--adjacent-sidecars" in sys.argv, "force": "--force" in sys.argv})+"\n")
cull = arg("--cull"); out = arg("--output"); profile = arg("--profile")
sample = int(arg("--sample","0") or 0)
os.makedirs(out, exist_ok=True)
xmpdir = os.path.join(out, "xmp"); os.makedirs(xmpdir, exist_ok=True)
scores = json.load(open(os.path.join(cull,"scores.json"), encoding="utf-8"))
sel = [r for r in scores if r.get("is_keeper")]
if sample > 0: sel = sel[:sample]
for r in sel:
    stem = os.path.splitext(r["file"])[0]
    with open(os.path.join(xmpdir, stem + ".xmp"), "w", encoding="utf-8") as f:
        f.write('<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" '
                'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:RDF><rdf:Description rdf:about="" '
                'crs:ProcessVersion="11.0" crs:AlreadyApplied="False" crs:Exposure2012="0"/></rdf:RDF></x:xmpmeta>')
with open(os.path.join(out,".state.json"),"w",encoding="utf-8") as f: json.dump({"completed":{}}, f)
with open(os.path.join(out,"scores.json"),"w",encoding="utf-8") as f: json.dump(scores, f)
with open(os.path.join(out,"metadata.json"),"w",encoding="utf-8") as f:
    json.dump({"total": len(scores), "style_profile": profile}, f)
with open(os.path.join(out,"report.html"),"w",encoding="utf-8") as f: f.write("<html></html>")
sys.exit(0)
'''

FAKE_COMPOSE = r'''
import json, os, shutil, sys
def arg(n):
    return sys.argv[sys.argv.index(n) + 1]
log = os.environ.get("PHOTO_EXPORT_TEST_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"stage":"compose","argv":sys.argv[1:]})+"\n")
shutil.copytree(arg("--merged-develop"), os.path.join(arg("--output"), "xmp-merged"), dirs_exist_ok=True)
'''


FAKE_RENDER = r'''
import json, os, shutil, sys
def arg(n, d=None):
    return sys.argv[sys.argv.index(n)+1] if n in sys.argv and sys.argv.index(n)+1 < len(sys.argv) else d
log = os.environ.get("PHOTO_EXPORT_TEST_LOG")
if log:
    open(log, "a", encoding="utf-8").write(json.dumps({"stage":"render","argv":sys.argv[1:]})+"\n")
cull = arg("--cull"); out = arg("--output"); xmp = arg("--xmp")
sample = int(arg("--sample","0") or 0)
fmt = arg("--format","jpeg"); ext = {"jpeg":".jpg","tiff":".tif","png":".png"}[fmt]
q = int(arg("--jpeg-quality","92")); mle = arg("--max-long-edge")
rendered = os.path.join(out, "rendered"); os.makedirs(rendered, exist_ok=True)
os.makedirs(os.path.join(out,"logs"), exist_ok=True)
scores = json.load(open(os.path.join(cull,"scores.json"), encoding="utf-8"))
keepers = [r for r in scores if r.get("is_keeper")]
total_before = len(keepers)
work = keepers[:sample] if sample > 0 else keepers
xmp_used = []
images = []
for r in work:
    stem = os.path.splitext(r["file"])[0]
    with open(os.path.join(rendered, stem + ext), "wb") as f: f.write(b"\xff\xd8\xff\xe0FAKERENDERED\xff\xd9")
    # record preferred xmp resolution
    cand = os.path.join(xmp or "", stem + ".xmp")
    xmp_used.append(os.path.isfile(cand))
    images.append({"status":"ok", "source":os.path.join(arg("--source"), r["file"]),
                   "output":os.path.join(rendered, stem + ext)})
    with open(os.path.join(out,"logs", stem + ".json"),"w",encoding="utf-8") as f:
        json.dump({"applied_fields":["crs:Exposure2012"],"unsupported_fields":["crs:CameraProfile"],"status":"ok"}, f)
if "--emit-xmp" in sys.argv:
    xo = os.path.join(out, "rendered-xmp"); os.makedirs(xo, exist_ok=True)
    for r, row in zip(work, images):
        stem = os.path.splitext(r["file"])[0]
        src = os.path.join(xmp or "", stem + ".xmp")
        dst = os.path.join(xo, stem + ".xmp")
        if os.path.isfile(src): shutil.copyfile(src, dst)
        else:
            with open(dst,"w",encoding="utf-8") as f: f.write("<x/>")
        row["emitted_xmp"] = dst
sample_mode = sample > 0
summary = {"schema_version":1,"tool":"photo-render","status":"sample" if sample_mode else "ok",
    "claim":"","sample_mode":sample_mode,"full_pipeline_claim": (not sample_mode),
    "renderer":"builtin (photo-render deterministic subset)","renderer_backend":"builtin",
    "format":fmt,"jpeg_quality":q,"color_space":"sRGB","max_long_edge": (int(mle) if mle else None),
    "recursive": "--recursive" in sys.argv, "keep_pairs": "--keep-pairs" in sys.argv, "emit_xmp": "--emit-xmp" in sys.argv,
    "sample": (sample if sample_mode else None),"total_candidates": total_before,
    "counts":{"total":len(work),"ok":len(work),"error":0,"applied_field_instances":len(work),"unsupported_field_instances":len(work)},
    "applied_fields":{"crs:Exposure2012":len(work)},"unsupported_fields":["crs:CameraProfile","crs:Bogus"],
    "unsupported_field_counts":{"crs:CameraProfile":len(work),"crs:Bogus":len(work)},
    "xmp_arg": (os.path.abspath(xmp) if xmp else None), "xmp_preferred_used": any(xmp_used), "images":images}
with open(os.path.join(out,"summary.json"),"w",encoding="utf-8") as f: json.dump(summary, f, sort_keys=True)
with open(os.path.join(out,"report.html"),"w",encoding="utf-8") as f: f.write("<html></html>")
sys.exit(0)
'''


def make_fake_siblings(root: str, python: str) -> str:
    skills = os.path.join(root, "skills")
    specs = {"photo-cull": FAKE_CULL, "photo-develop": FAKE_DEVELOP,
             "photo-compose": FAKE_COMPOSE, "photo-render": FAKE_RENDER}
    for name, body in specs.items():
        scripts = os.path.join(skills, name, "scripts")
        os.makedirs(scripts, exist_ok=True)
        with open(os.path.join(scripts, "run_pipeline.py"), "w", encoding="utf-8") as fh:
            fh.write(body)
    return skills


def read_log(path: str) -> list[dict]:
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def tree_hashes(root: str) -> dict:
    import hashlib
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for n in files:
            p = os.path.join(dirpath, n)
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                h.update(fh.read())
            out[os.path.normcase(os.path.abspath(p))] = h.hexdigest()
    return out
