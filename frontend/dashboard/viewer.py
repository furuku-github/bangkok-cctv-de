"""Photo + bounding-box viewer (plain HTML/SVG in an iframe).

The browser loads the photo itself (R2 URL from the API, or a data: URI for local files) and the
boxes are drawn as SVG on top, so they stay sharp at any size. Class chips toggle each class."""

from __future__ import annotations

import json

import streamlit as st

from .i18n import T, cls_label
from .theme import CLASS_COLOR, CLASSES, INK, INK_2, LINE, MUTED, SURFACE


def detection_viewer(payload: dict, max_h: int = 380) -> None:
    img = payload.get("image") or {}
    url = img.get("url")
    w, h = int(img.get("width") or 352), int(img.get("height") or 288)
    status = payload.get("status", "")
    dets = payload.get("detections") or []
    boxes = [{"c": d.get("class"), "p": d.get("confidence"), **(d.get("bbox") or {})}
             for d in dets if d.get("class") in CLASS_COLOR]

    overlay_msg = ""
    if status == "not_processed":
        overlay_msg = T("ยังไม่มีกรอบตรวจจับ · รอ API รูปภาพ", "No boxes yet · waiting for the photo API")
    elif status in ("blank", "frozen"):
        overlay_msg = T("ภาพนี้ถูกข้าม", "Frame skipped") + f" ({status})"
    elif status in ("error", "missing"):
        overlay_msg = T("โหลดภาพไม่สำเร็จ", "Could not load this image")

    cfg = {
        "url": url, "w": w, "h": h, "boxes": boxes, "msg": overlay_msg,
        "classes": [{"key": c, "label": cls_label(c), "color": CLASS_COLOR[c]} for c in CLASSES],
        "showLabel": T("แสดงกรอบ", "Show boxes"),
        "noImage": T("ไม่มีภาพ", "No image"),
    }
    html = f"""
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Thai:wght@400;600&display=swap">
<style>
  body {{ margin:0; font-family: "IBM Plex Sans Thai","IBM Plex Sans",system-ui,"Segoe UI","Leelawadee UI",sans-serif; color:{INK}; background:transparent; }}
  .wrap {{ display:flex; flex-direction:column; gap:10px; }}
  .stage {{ display:flex; justify-content:center; background:{LINE}; border-radius:10px; padding:0; overflow:hidden; }}
  .frame {{ position:relative; line-height:0; width:min(100%, {round(max_h * w / h)}px); }}
  .frame img {{ display:block; width:100%; height:auto; image-rendering:auto; }}
  .frame svg {{ position:absolute; inset:0; width:100%; height:100%; }}
  .frame rect.halo {{ fill:none; stroke:rgba(0,0,0,.55); stroke-width:4; vector-effect:non-scaling-stroke; }}
  .frame rect.box {{ stroke-width:2; vector-effect:non-scaling-stroke; fill-opacity:.10; }}
  .frame g.off {{ display:none; }}
  .frame g:hover rect.box {{ stroke-width:3; fill-opacity:.25; }}
  .msg {{ position:absolute; left:10px; right:10px; bottom:10px; line-height:1.3; font-size:13px; background:rgba(252,252,251,.92);
         color:{INK_2}; border:1px dashed {MUTED}; border-radius:8px; padding:7px 10px; }}
  .empty {{ padding:60px 10px; color:{INK_2}; line-height:1.4; }}
  .bar {{ display:flex; flex-wrap:wrap; gap:6px; align-items:center; }}
  .chip {{ font:inherit; font-size:13px; display:inline-flex; align-items:center; gap:6px; cursor:pointer; border:1px solid {LINE};
          background:{SURFACE}; color:{INK}; border-radius:999px; padding:4px 11px 4px 9px; }}
  .chip i {{ width:10px; height:10px; border-radius:3px; display:inline-block; }}
  .chip b {{ font-weight:600; }}
  .chip[aria-pressed="false"] {{ color:{MUTED}; }}
  .chip[aria-pressed="false"] i {{ background:transparent !important; box-shadow: inset 0 0 0 1.5px {MUTED}; }}
  .chip:focus-visible, .tg input:focus-visible {{ outline:2px solid #2370cd; outline-offset:2px; }}
  .tg {{ margin-left:auto; font-size:13px; color:{INK_2}; display:inline-flex; gap:6px; align-items:center; cursor:pointer; }}
</style>
<div class="wrap">
  <div class="stage"><div class="frame" id="frame"></div></div>
  <div class="bar" id="bar"></div>
</div>
<script>
const cfg = {json.dumps(cfg, ensure_ascii=False)};
const frame = document.getElementById('frame'), bar = document.getElementById('bar');
const off = new Set();
if (!cfg.url) {{
  frame.innerHTML = '<div class="empty">' + cfg.noImage + '</div>';
}} else {{
  const img = document.createElement('img'); img.src = cfg.url; img.alt = '';
  frame.appendChild(img);
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${{cfg.w}} ${{cfg.h}}`); svg.setAttribute('preserveAspectRatio', 'none');
  const color = Object.fromEntries(cfg.classes.map(c => [c.key, c.color]));
  const label = Object.fromEntries(cfg.classes.map(c => [c.key, c.label]));
  for (const b of cfg.boxes) {{
    const g = document.createElementNS(NS, 'g'); g.dataset.c = b.c;
    const t = document.createElementNS(NS, 'title');
    t.textContent = label[b.c] + (b.p != null ? ` ${{(b.p * 100).toFixed(0)}}%` : '');
    g.appendChild(t);
    for (const cls of ['halo', 'box']) {{
      const r = document.createElementNS(NS, 'rect');
      r.setAttribute('class', cls);
      r.setAttribute('x', b.x1); r.setAttribute('y', b.y1);
      r.setAttribute('width', Math.max(0, b.x2 - b.x1)); r.setAttribute('height', Math.max(0, b.y2 - b.y1));
      if (cls === 'box') {{ r.setAttribute('stroke', color[b.c]); r.setAttribute('fill', color[b.c]); }}
      g.appendChild(r);
    }}
    svg.appendChild(g);
  }}
  frame.appendChild(svg);
  if (cfg.msg) {{ const m = document.createElement('div'); m.className = 'msg'; m.textContent = cfg.msg; frame.appendChild(m); }}
  const render = () => svg.querySelectorAll('g').forEach(g => g.classList.toggle('off', off.has(g.dataset.c) || !tg.checked));
  for (const c of cfg.classes) {{
    const n = cfg.boxes.filter(b => b.c === c.key).length;
    const btn = document.createElement('button'); btn.className = 'chip'; btn.type = 'button';
    btn.setAttribute('aria-pressed', 'true');
    btn.innerHTML = `<i style="background:${{c.color}}"></i>${{c.label}} <b>${{cfg.boxes.length ? n : '–'}}</b>`;
    btn.onclick = () => {{ off.has(c.key) ? off.delete(c.key) : off.add(c.key); btn.setAttribute('aria-pressed', String(!off.has(c.key))); render(); }};
    bar.appendChild(btn);
  }}
  const lab = document.createElement('label'); lab.className = 'tg';
  const tg = document.createElement('input'); tg.type = 'checkbox'; tg.checked = true; tg.onchange = render;
  lab.appendChild(tg); lab.appendChild(document.createTextNode(cfg.showLabel)); bar.appendChild(lab);
}}
</script>
"""
    st.iframe(html, height=max_h + 58)
