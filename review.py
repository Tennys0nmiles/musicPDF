"""The review page: each page of the original beside the new score, to check one against the
other by eye. Pointing at a bar lights it up on both sides.

The new score is shown as it is in the PDF made. Its pages need not break where the
original's do, so beside each original page stand the new pages that hold its bars, with
the lines that belong to another original page faded.

Served by the app (musicpdf.py), the page also edits: a note picked in the new score opens a
small card at it (pitch, sharp or flat, octave, length, dot, rest, chord, lyric; arrow keys
too), a bar picked says what is doubtful in it and how its voices add up (edit.py makes the
changes); the title and credits too. The new score is engraved again after each change, and
the result can be saved (library.py).
"""
import hashlib, html, json

from PIL import Image

import audit, engrave

DPI = 150   # sharp when a page fills half a screen


def originals(f: audit.Facts) -> list[dict]:
    """The original's pages, each a picture with its bars' boxes (bar, x, y, w, h)."""
    k = DPI / 300
    pages = []
    for n, file in enumerate(f.page_files, 1):
        im = Image.open(file).convert("L")
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        bars = [[st.measure, round(st.left * k), round(s.staves[0][0] * k),
                 round((st.right - st.left) * k), round((s.staves[-1][1] - s.staves[0][0]) * k)]
                for s in f.book.systems if s.sheet == n for st in s.stacks]
        pages.append({"img": audit._png(im), "w": im.width, "h": im.height, "bars": bars})
    return pages


def scores(f: audit.Facts, cache: dict | None = None) -> list[dict]:
    """The new score (and, when transposed, the score as read) page by page, each page with
    an id that changes with its picture. `cache` (id -> picture) saves encoding pages
    that came out the same as before an edit."""
    out = []
    for eng, key, what in ((f.transposed, f.dst_key, "New key"), (f.as_read, f.src_key, "Same key as the original")):
        if eng is None:
            continue
        pics, boxes = audit.engraved_pages(eng, DPI)
        pages = []
        for p in pics:
            pid = hashlib.sha1(p.tobytes()).hexdigest()[:16]
            if cache is None or pid not in cache:
                img = audit._png(p)
                if cache is not None:
                    cache[pid] = img
            else:
                img = cache[pid]
            pages.append({"id": pid, "img": img, "w": p.width, "h": p.height})
        k = DPI / 72
        out.append({"name": what, "key": engrave.key_name(key), "pages": pages,
                    "bars": [[page, round(x), round(y), round(w), round(h)] for page, x, y, w, h in boxes],
                    # each notehead and rest: page, x, y, w, h, part, bar, note, its pitch as drawn
                    # (step, alter, octave; step None for a rest), staff
                    "heads": [[page, round(x * k, 1), round(y * k, 1), round(w * k, 1), round(h * k, 1), part, bar, note,
                               *(pitch if pitch else (None, 0, 0)), staff]
                              for page, x, y, w, h, part, bar, note, pitch, staff in getattr(eng, "notes", [])]})
    return out


def notes(f: audit.Facts) -> dict[int, list[str]]:
    """What to say about a bar: the reader's doubt, notes not drawn, a transposition slip."""
    out: dict[int, list[str]] = {}
    for i in sorted(f.unsure):
        out.setdefault(i, []).append("the reader was unsure of this bar")
    for i, n in f.lost.items():
        out.setdefault(i, []).append(f"{n} note{'' if n == 1 else 's'} could not be placed in the new score")
    for i, what in (f.result.wrong if f.result else {}).items():
        out.setdefault(i, []).append("not transposed exactly: " + "; ".join(what))
    return out


def data(f: audit.Facts, cache: dict | None = None) -> dict:
    """Everything the page shows ({} when there is no original to show)."""
    if not f.page_files:
        return {}
    return {"pages": originals(f), "scores": scores(f, cache), "notes": notes(f)}


def build(f: audit.Facts, title: str = "") -> str:
    """The review page (self-contained HTML); "" when there is no original to show."""
    d = data(f)
    return page(d, title) if d else ""


def page(d: dict, title: str = "", edit: dict | None = None) -> str:
    """The page for `d` (see data). `edit`: served by the app, with the editor on: {"job":
    the run's id, "name": its name, "saved": whether it is in the library, "keys": [[fifths,
    name], ...], "key": the key it is transposed to (None: not transposed), "src": the
    original's key's name}."""
    d = dict(d, edit=edit)
    return (PAGE.replace("__TITLE__", html.escape(title or "musicPDF"))
            .replace("__DATA__", json.dumps(d).replace("</", "<\\/")))


PAGE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Review · __TITLE__</title>
<style>
:root{--fg:#1d1d1f;--muted:#5f6368;--bg:#eceff1;--bar:#fff;--line:#d5d9dd;--on:#1a73e8;--unsure:#b06000;--warn:#b3261e;--field:#fff}
@media (prefers-color-scheme:dark){:root{--fg:#e8eaed;--muted:#a5abb1;--bg:#17181a;--bar:#25262a;--line:#3c4043;--on:#8ab4f8;--unsure:#fdba5c;--warn:#f28b82;--field:#1d1e21}}
*{box-sizing:border-box}
body{font:15px/1.45 system-ui;margin:0;color:var(--fg);background:var(--bg)}
header{position:sticky;top:0;z-index:3;background:var(--bar);border-bottom:1px solid var(--line);padding:.55rem 1rem;
 display:flex;flex-wrap:wrap;gap:.45rem 1rem;align-items:center}
h1{font-size:1rem;margin:0;max-width:16rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
button,select,input{font:inherit;color:inherit}
button{background:none;border:1px solid var(--line);border-radius:7px;padding:.3rem .75rem;cursor:pointer}
button:disabled{opacity:.4;cursor:default} button:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--on);outline-offset:1px}
button.primary{background:var(--on);border-color:var(--on);color:var(--bar)}
select,input{background:var(--field);border:1px solid var(--line);border-radius:6px;padding:.2rem .3rem}
.group{display:flex;align-items:center;gap:.4rem;flex-wrap:wrap}
.seg button{border-radius:0;margin-left:-1px} .seg button:first-child{border-radius:7px 0 0 7px;margin:0} .seg button:last-child{border-radius:0 7px 7px 0}
.seg{gap:0} .seg [aria-pressed=true]{background:var(--on);border-color:var(--on);color:var(--bar)}
#where{font-variant-numeric:tabular-nums;min-width:6.5rem;text-align:center}
#info{flex-basis:100%;margin:0;color:var(--muted);font-size:.9rem;min-height:1.3em} #info.unsure{color:var(--unsure)}
#state{color:var(--muted);font-size:.88rem} #state.warn{color:var(--warn)}
main{display:grid;grid-template-columns:1fr 1fr;gap:1rem;padding:.8rem 1rem 3rem;max-width:120rem;margin:auto}
h2{font-size:.85rem;font-weight:600;color:var(--muted);margin:0 0 .4rem}
.sheet{position:relative;background:#fff;margin-bottom:1rem;box-shadow:0 1px 4px rgba(0,0,0,.3)}
.sheet img{display:block;width:100%;height:auto}
.b{position:absolute;border-radius:3px;cursor:pointer}
.b.unsure{background:rgba(255,152,0,.17)} .b.hot{background:rgba(26,115,232,.2)} .b.pick{outline:2.5px solid #1a73e8}
.fade{position:absolute;left:0;right:0;background:rgba(255,255,255,.78);pointer-events:none}
.pop{position:absolute;z-index:6;background:var(--bar);border:1px solid var(--line);border-radius:12px;
 box-shadow:0 6px 22px rgba(0,0,0,.28);padding:.5rem .65rem .55rem;width:max-content;max-width:min(25rem,calc(100vw - 16px))}
.pop .hd{display:flex;align-items:baseline;gap:.5rem;margin-bottom:.3rem} .pop .hd b{font-size:1.1rem}
.pop .hd [data-k=close]{margin-left:auto;border:none;min-width:1.8rem;height:1.8rem;font-size:1.15rem;align-self:center}
.pop .r{display:flex;align-items:center;gap:.22rem;margin:.28rem 0;flex-wrap:wrap} .pop .r i{width:.35rem}
.pop .lab{width:3.3rem;font-size:.8rem;color:var(--muted)} .pop .r input{flex:1;min-width:7rem}
.pop .acts button{font-size:.88rem;padding:.25rem .6rem}
.pop .fill{font-size:.82rem;color:var(--muted);margin-top:.15rem} .pop .fill.off{color:var(--warn);font-weight:600}
.pop .part{font-weight:600;font-size:.88rem;margin:.45rem 0 .1rem}
.pop .keys{font-size:.74rem;color:var(--muted);margin-top:.35rem;border-top:1px solid var(--line);padding-top:.3rem}
.warnc{color:var(--unsure)}
.ib{min-width:2.05rem;height:2.05rem;padding:0 .3rem;display:inline-flex;align-items:center;justify-content:center;border-radius:7px;font-size:1rem;line-height:1}
.ib[aria-pressed=true]{background:var(--on);border-color:var(--on);color:var(--bar)}
.ib svg{width:13px;height:20px;fill:currentColor;stroke:currentColor} .ib sup,.ib sub{font-size:.62em}
.ib.acc{font-size:1.3rem} .ib .dot{width:6px;height:6px;border-radius:50%;background:currentColor;display:block}
.ring{position:absolute;aspect-ratio:1;border:2px solid #1a73e8;border-radius:50%;pointer-events:none;transform:translate(-50%,-50%)}
.ring.hover{border-color:rgba(26,115,232,.55)} .ring.sel{background:rgba(26,115,232,.16);border-width:2.5px}
#right.onnote .b{cursor:pointer}
.small{font-size:.85rem;color:var(--muted)} .tiny{padding:.15rem .45rem;font-size:.85rem}
.notice{background:rgba(255,152,0,.13);border-radius:8px;padding:.45rem .6rem;margin:.2rem 0 .4rem;font-size:.9rem}
label.f{display:block;margin:.5rem 0} label.f input{display:block;width:100%;margin-top:.15rem}
#busy{position:fixed;z-index:5;left:50%;top:.6rem;transform:translateX(-50%);background:var(--on);color:var(--bar);
 border-radius:999px;padding:.2rem .9rem;font-size:.88rem}
@media (max-width:44rem){main{grid-template-columns:1fr;gap:.2rem;padding:.6rem} header{padding:.4rem .6rem;gap:.35rem .5rem}
 h1{display:none} button{padding:.35rem .6rem} #where{min-width:5.6rem} #info{min-height:0} #info:not(.unsure){font-size:.8rem}
 body.popped main{padding-bottom:55vh}
 .pop{position:fixed;left:0!important;right:0;top:auto!important;bottom:0;max-width:none;width:auto;max-height:52vh;overflow:auto;
  border-radius:14px 14px 0 0;padding-bottom:1rem} .ib{min-width:2.4rem;height:2.4rem}}
@media print{header,.pop,#busy{display:none}}
</style>
<header>
 <h1 title="__TITLE__">__TITLE__</h1>
 <div class=group><button id=prev aria-label="Previous page">&larr;</button><span id=where></span><button id=next aria-label="Next page">&rarr;</button></div>
 <div class="group seg" id=which role=group aria-label="Show the new score in"></div>
 <button id=unsure></button>
 <div class=group id=tools hidden>
  <button id=undo disabled title="Undo the last change">Undo</button>
  <button id=texts>Title &amp; credits</button>
  <label class=small>Key <select id=key></select></label>
  <button id=save class=primary>Save</button><button id=saveas>Save a copy</button>
  <button id=pdf>PDF</button><button id=print>Print</button>
  <span id=state aria-live=polite></span>
 </div>
 <p id=info aria-live=polite></p>
</header>
<main><section><h2>Original</h2><div id=left></div></section><section><h2 id=rname></h2><div id=right></div></section></main>
<div id=pop class=pop hidden role=dialog aria-label="Change"></div>
<div id=busy hidden>Updating the score…</div>
<script id=data type=application/json>__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent), $ = id => document.getElementById(id), E = D.edit;
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let unsure = [];
const pageOf = {}; D.pages.forEach((p, n) => p.bars.forEach(b => pageOf[b[0]] = n));
const HINT = (matchMedia('(hover:none)').matches ? 'Tap a bar to find it in the other score.' : 'Point at a bar to find it on the other side. Arrow keys turn the page.') +
  (E ? (matchMedia('(hover:none)').matches ? ' Tap' : ' Click') + ' a note in the new score to change it.' : '');
let page = 0, score = 0, pick = null;
let editClick = () => false, editKey = () => false, editGoTo = () => {}, afterDraw = () => {}, closePop = () => {};   // (the editor's)

function sheet(p, bars) {           // a page picture with a box over each of its bars
  const el = document.createElement('div'); el.className = 'sheet';
  const im = new Image(p.w, p.h); im.src = p.img; im.alt = ''; el.append(im);
  for (const [i, x, y, w, h] of bars) {
    const b = document.createElement('div'), pad = 0.12 * h + 8;
    b.className = 'b' + (D.notes[i] ? ' unsure' : ''); b.dataset.bar = i;
    b.style.cssText = `left:${100 * x / p.w}%;top:${100 * (y - pad) / p.h}%;width:${100 * w / p.w}%;height:${100 * (h + 2 * pad) / p.h}%`;
    el.append(b);
  }
  return el;
}
function fade(el, p, from, to) {
  const f = document.createElement('div'); f.className = 'fade';
  f.style.top = 100 * from / p.h + '%'; f.style.height = 100 * (to - from) / p.h + '%'; el.append(f);
}
function draw() {
  unsure = Object.keys(D.notes).map(Number).sort((a, b) => a - b);
  $('unsure').hidden = !unsure.length; $('unsure').textContent = `Next unsure bar (${unsure.length})`;
  score = Math.min(score, D.scores.length - 1);
  const P = D.pages[page], S = D.scores[score], mine = new Set(P.bars.map(b => b[0]));
  $('where').textContent = `Page ${page + 1} of ${D.pages.length}`;
  $('prev').disabled = page === 0; $('next').disabled = page === D.pages.length - 1;
  const left = sheet(P, P.bars); left.firstChild.alt = `Original, page ${page + 1}`;
  $('left').replaceChildren(left);
  const held = [...new Set([...mine].filter(i => S.bars[i]).map(i => S.bars[i][0]))].sort((a, b) => a - b);
  $('rname').textContent = (D.scores.length > 1 ? 'New score' : 'Score as read') + ' · ' + S.key +
    (held.length ? ` · page ${held.map(q => q + 1).join(' and ')}` : '');
  $('right').replaceChildren(...held.map(q => {
    const p = S.pages[q], all = S.bars.map((b, i) => [i, ...b]).filter(b => b[1] === q).map(([i, , ...r]) => [i, ...r]);
    const ours = all.filter(b => mine.has(b[0])), others = all.filter(b => !mine.has(b[0]));
    const top = Math.min(...ours.map(b => b[2])), bottom = Math.max(...ours.map(b => b[2] + b[4]));
    const above = others.filter(b => b[2] + b[4] <= top), below = others.filter(b => b[2] >= bottom);
    const el = sheet(p, ours); el.firstChild.alt = `New score, page ${q + 1}`; el.dataset.page = q; el._p = p;
    if (above.length) fade(el, p, 0, (Math.max(...above.map(b => b[2] + b[4])) + top) / 2);
    if (below.length) fade(el, p, (Math.min(...below.map(b => b[2])) + bottom) / 2, p.h);
    return el;
  }));
  if (!P.bars.length) $('right').textContent = 'No music was read on this page.';
  mark('pick', pick); say(pick); afterDraw();
}
function mark(cls, bar) {
  document.querySelectorAll('.b.' + cls).forEach(b => b.classList.remove(cls));
  if (bar !== null) document.querySelectorAll(`.b[data-bar="${bar}"]`).forEach(b => b.classList.add(cls));
}
function say(bar) {
  const n = bar !== null && D.notes[bar];
  $('info').textContent = bar === null ? HINT : `Bar ${bar + 1}` + (n ? ': ' + n.join('; ') + '. Compare it with the original.' : '');
  $('info').className = n ? 'unsure' : '';
}
function turn(n) { if (n >= 0 && n < D.pages.length) { closePop(); page = n; pick = null; draw(); scrollTo(0, 0); } }
$('prev').onclick = () => turn(page - 1); $('next').onclick = () => turn(page + 1);
addEventListener('keydown', e => {
  if (editKey(e)) return;
  if (e.altKey || e.ctrlKey || e.metaKey || e.target.closest('input,select,textarea')) return;
  if (e.key === 'ArrowLeft') turn(page - 1); if (e.key === 'ArrowRight') turn(page + 1);
});
function scoreButtons() {
  $('which').replaceChildren(...(D.scores.length < 2 ? [] : D.scores.map((s, n) => {
    const b = document.createElement('button'); b.textContent = s.name; b.title = s.key; b.setAttribute('aria-pressed', n === score);
    b.onclick = () => { score = n; scoreButtons(); draw(); };
    return b;
  })));
}
function goTo(bar) {
  page = pageOf[bar]; pick = bar; draw();
  document.querySelector(`#left .b[data-bar="${bar}"]`).scrollIntoView({block: 'center'});
  if (E) editGoTo(bar);
}
$('unsure').onclick = () => {
  const after = pick !== null ? pick : Math.min(...D.pages[page].bars.map(b => b[0]), Infinity) - 1;
  const shown = unsure.filter(i => i in pageOf), to = shown.find(i => i > after) ?? shown[0];
  if (to !== undefined) goTo(to);
};
document.querySelector('main').addEventListener('pointerover', e => {
  const b = e.target.closest('.b'); mark('hot', b ? +b.dataset.bar : null); say(b ? +b.dataset.bar : pick); });
document.querySelector('main').addEventListener('click', e => {
  if (E && editClick(e)) return;
  const b = e.target.closest('.b');
  pick = b && +b.dataset.bar !== pick ? +b.dataset.bar : null; mark('pick', pick); say(pick); });
scoreButtons(); draw();

// ------------------------------------------------------------ editing (served by the app)
// Pick a note in the new score: a small card of changes opens at it. Pick elsewhere in a
// bar: what is said about the bar, its voices' beats and its words. Changes are made to the
// score as read (edit.py), so pitches go through the original's key: a step up follows its
// key signature, and sharp, flat or natural is set as the new score shows the note.
if (E) {
  const STEPS = ['C', 'D', 'E', 'F', 'G', 'A', 'B'], ACC = {'-2': '𝄫', '-1': '♭', 0: '', 1: '♯', 2: '𝄪'};
  const LENS = [['whole', 'Whole note', 7], ['half', 'Half note', 6], ['quarter', 'Quarter note', 5],
                ['eighth', 'Eighth note', 4], ['16th', '16th note', 3], ['32nd', '32nd note', 2]];
  const keyAlter = (fifths, step) => fifths > 0 && 'FCGDAEB'.indexOf(step) < fifths ? 1 : fifths < 0 && 'BEADGCF'.indexOf(step) < -fifths ? -1 : 0;
  const PHONE = matchMedia('(max-width:44rem)'), TOUCH = matchMedia('(hover:none)').matches;
  const pop = $('pop');
  let views = {}, sel = null, card = null, cardBar = null, anchor = null, dirty = false, busy = false, undoable = 0, adding = false;
  const images = {};   // page id -> picture, so an edit's reply need not send pages that did not change
  D.scores.forEach(s => s.pages.forEach(p => images[p.id] = p.img));
  document.body.classList.add('edit');
  $('tools').hidden = false;
  setInterval(() => fetch('/ping').catch(() => {}), 10000);   // the app stays open while this page is
  addEventListener('beforeunload', e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  const state = (text, warn) => { $('state').textContent = text; $('state').className = warn ? 'warn' : ''; };
  const offline = () => state('Could not reach musicPDF: is it still open?', true);
  state(E.saved ? 'Saved' : 'Not saved yet');
  $('key').innerHTML = `<option value="">as the original (${esc(E.src)})</option>` +
    E.keys.map(([f, name]) => `<option value="${f}">${esc(name)}</option>`).join('');
  $('key').value = E.key === null ? '' : String(E.key);

  function icon(t) {   // a note of that length, drawn small
    const open = t === 'whole' || t === 'half', flags = {eighth: 1, '16th': 2, '32nd': 3}[t] || 0;
    let s = '<svg viewBox="0 0 15 23" aria-hidden="true"><ellipse cx="5.6" cy="18" rx="4.3" ry="3" transform="rotate(-22 5.6 18)" ' +
            (open ? 'fill="none" stroke-width="1.7"' : 'stroke="none"') + '/>';
    if (t !== 'whole') s += '<path d="M9.5 17V2" fill="none" stroke-width="1.4"/>';
    for (let k = 0; k < flags; k++) s += `<path d="M9.5 ${2 + 3.6 * k}c.4 3 4.4 3.6 3.6 8" fill="none" stroke-width="1.4"/>`;
    return s + '</svg>';
  }
  const btn = (k, label, title, on) => `<button class=ib data-k="${k}" title="${esc(title)}" aria-label="${esc(title)}"` +
    (on === undefined ? '' : ` aria-pressed=${!!on}`) + `>${label}</button>`;
  const beats = q => { const w = Math.floor(q + 1e-9), f = q - w, fr = {0.25: '¼', 0.5: '½', 0.75: '¾'}[Math.round(f * 4) / 4];
    return Math.abs(f) < 1e-6 ? String(w) : fr ? (w ? w : '') + fr : q.toFixed(2); };
  const fill = (p, s, x) => {
    const off = x.expected !== null && Math.abs(x.length - x.expected) > 1e-6;
    return `<div class="fill${off ? ' off' : ''}">${p.staves.length > 1 ? `Staff ${s.staff}, v` : 'V'}oice ${esc(x.voice)}: ` +
      (x.expected === null ? `${beats(x.length)} beats` : `${beats(x.length)} of ${beats(x.expected)} beats`) +
      (off ? ' (does not fill the bar)' : '') + '</div>';
  };

  // ---- where the notes are
  const shown = () => new Set(D.pages[page].bars.map(b => b[0]));
  const findHead = at => at && D.scores[score].heads.find(h => h[5] === at.part && h[6] === at.bar && h[7] === at.note);
  const sheetOf = h => document.querySelector(`#right .sheet[data-page="${h[0]}"]`);
  function rectOf(h) {   // the head's box on screen
    const sh = sheetOf(h); if (!sh) return null;
    const r = sh.getBoundingClientRect(), k = r.width / sh._p.w;
    return {left: r.left + h[1] * k, top: r.top + h[2] * k, width: h[3] * k, height: h[4] * k,
            right: r.left + (h[1] + h[3]) * k, bottom: r.top + (h[2] + h[4]) * k};
  }
  function near(e) {   // the notehead or rest under the pointer, if any
    const sh = e.target.closest && e.target.closest('#right .sheet'); if (!sh || !sh._p) return null;
    const r = sh.getBoundingClientRect(), k = sh._p.w / r.width, q = +sh.dataset.page, mine = shown();
    const x = (e.clientX - r.left) * k, y = (e.clientY - r.top) * k, reach = (TOUCH ? 16 : 8) * k;
    let best = null, bd = Infinity;
    for (const h of D.scores[score].heads) {
      if (h[0] !== q || !mine.has(h[6])) continue;
      const cx = h[1] + h[3] / 2, cy = h[2] + h[4] / 2;
      const d = Math.hypot(Math.max(Math.abs(x - cx) - h[3] / 2, 0), Math.max(Math.abs(y - cy) - h[4] / 2, 0));
      const score_ = d + 0.05 * Math.hypot(x - cx, y - cy);
      if (d <= reach && score_ < bd) { best = h; bd = score_; }
    }
    return best;
  }
  function ring(h, cls) {
    const sh = sheetOf(h); if (!sh) return;
    const p = sh._p, d = Math.max(h[3], h[4]) * 1.9 + 8, el = document.createElement('div');
    el.className = 'ring ' + cls;
    el.style.cssText = `left:${100 * (h[1] + h[3] / 2) / p.w}%;top:${100 * (h[2] + h[4] / 2) / p.h}%;width:${100 * d / p.w}%`;
    sh.append(el);
  }
  function rings() {
    document.querySelectorAll('#right .ring.sel').forEach(r => r.remove());
    const h = card === 'note' && findHead(sel); if (h) ring(h, 'sel');
  }
  $('right').addEventListener('pointermove', e => {
    if (TOUCH) return;
    const h = near(e);
    document.querySelectorAll('#right .ring.hover').forEach(r => r.remove());
    $('right').classList.toggle('onnote', !!h);
    if (h && !(sel && h[5] === sel.part && h[6] === sel.bar && h[7] === sel.note)) ring(h, 'hover');
  });
  $('right').addEventListener('pointerleave', () => document.querySelectorAll('#right .ring.hover').forEach(r => r.remove()));

  // ---- the card
  function place() {
    if (pop.hidden || !anchor) return;
    if (PHONE.matches) { pop.style.left = pop.style.top = ''; return; }
    const r = anchor(); if (!r) return;
    const pw = pop.offsetWidth, ph = pop.offsetHeight, head = document.querySelector('header').getBoundingClientRect().bottom;
    const left = Math.min(Math.max(8, r.left + r.width / 2 - pw / 2), innerWidth - pw - 8);
    let top = r.bottom + 12;
    if (top + ph > innerHeight - 8 && r.top - ph - 12 >= head + 4) top = r.top - ph - 12;
    pop.style.left = left + scrollX + 'px'; pop.style.top = top + scrollY + 'px';
  }
  addEventListener('resize', place);
  function show(html, where) {
    pop.innerHTML = html; pop.hidden = false; anchor = where;
    document.body.classList.add('popped'); place(); wire();
  }
  closePop = () => {
    pop.hidden = true; card = null; sel = null; cardBar = null; anchor = null; adding = false;
    document.body.classList.remove('popped'); rings();
  };
  async function need(bar) {
    if (!views[bar]) views[bar] = await (await fetch(`/${E.job}/bar/${bar}`)).json();
    return views[bar];
  }
  function locate(v, at) {   // the note in the bar's view, its voice, staff and part, and its chord's head
    for (const p of v.parts) if (p.part === at.part) for (const s of p.staves) for (const x of s.voices) {
      let head = null;
      for (const n of x.notes) { if (!n.chord) head = n; if (n.note === at.note) return {p, s, x, n, head: n.chord ? head || n : n}; }
    }
    return null;
  }

  async function selectNote(h) {
    const at = {part: h[5], bar: h[6], note: h[7]};
    if (!(card === 'note' && sel && sel.bar === at.bar && sel.part === at.part && sel.note === at.note)) adding = false;
    sel = at; card = 'note'; pick = at.bar; mark('pick', pick); say(pick); rings();
    try { await need(at.bar); } catch (err) { return offline(); }
    if (card === 'note' && sel === at) showNote();
  }
  function showNote() {
    const h = findHead(sel), v = views[sel.bar], f = h && v && locate(v, sel);
    if (!f) return closePop();
    const {p, s, x, n, head} = f, L = head, shownPitch = h[8] ? {step: h[8], alter: h[9], octave: h[10]} : null;
    const lname = (LENS.find(l => l[0] === L.type) || [, L.type])[1].replace(' note', '').toLowerCase();
    const desc = (L.dots ? 'dotted ' : '') + lname + (n.rest ? ' rest' : n.chord ? ', in a chord' : n.grace ? ' grace note' : '') +
                 (L.tuplet ? ` (${L.tuplet === '3:2' ? 'triplet' : esc(L.tuplet)})` : '');
    let t = `<div class=hd><b>${n.rest ? 'Rest' : esc(shownPitch.step + ACC[shownPitch.alter] + shownPitch.octave)}</b>` +
            `<span class=small>${desc} · bar ${esc(v.number || sel.bar + 1)}</span>${btn('close', '×', 'Close (Esc)')}</div>`;
    if (n.unsure) t += '<div class="small warnc">The reader was unsure of this note.</div>';
    if (!n.rest)
      t += '<div class=r><span class=lab>Pitch</span>' + btn('up', '▲', 'Up a step (↑)') + btn('down', '▼', 'Down a step (↓)') + '<i></i>' +
           [[-1, '♭', 'Flat'], [0, '♮', 'Natural'], [1, '♯', 'Sharp']].map(([a, g, w]) => btn('acc' + a, g, w, shownPitch.alter === a).replace('class=ib', 'class="ib acc"')).join('') + '<i></i>' +
           btn('oup', '8<sup>va</sup>', 'An octave up (Shift+↑)') + btn('odown', '8<sub>vb</sub>', 'An octave down (Shift+↓)') + '</div>';
    if (!n.grace)
      t += '<div class=r><span class=lab>Length</span>' + LENS.map(([k, w, key]) => btn('len-' + k, icon(k), `${w} (${key})`, L.type === k)).join('') +
           btn('dot', '<span class=dot></span>', 'Dotted (.)', L.dots > 0) + '</div>';
    t += '<div class="r acts"><span class=lab></span>' + (n.rest ? btn('note', 'Make it a note', 'Make this rest a note') :
         btn('chord', '+ Note', 'Add a note a third above, to make a chord') +
         btn('delete', n.chord ? 'Remove' : 'Delete', n.chord ? 'Take this note out of the chord (Delete)' : 'Delete: a rest takes its place, so the beat stays (Delete)')) + '</div>';
    if (!n.rest && !n.chord && !n.grace) {
      const verses = [...new Set(p.staves.flatMap(z => z.voices.flatMap(y => y.notes.flatMap(m => m.lyrics.map(l => l.number)))))].sort();
      if (!verses.length && adding) verses.push('1');
      const own = Object.fromEntries(n.lyrics.map(l => [l.number, l]));
      for (const num of verses) {
        const l = own[num] || {text: '', syllabic: 'single'};
        const before = l.syllabic === 'middle' || l.syllabic === 'end', after = l.syllabic === 'middle' || l.syllabic === 'begin';
        t += `<div class="r ly" data-verse="${esc(num)}"><span class=lab>${verses.length > 1 ? 'Verse ' + esc(num) : 'Lyric'}</span>` +
             `<input value="${esc(l.text)}" aria-label="Lyric${verses.length > 1 ? ', verse ' + esc(num) : ''}" placeholder="syllable">` +
             `<button class=ib data-syl=before aria-pressed=${before} title="Joined to the syllable before">-a</button>` +
             `<button class=ib data-syl=after aria-pressed=${after} title="Joined to the next syllable">a-</button></div>`;
      }
      if (!verses.length) t += '<div class="r acts"><span class=lab></span>' + btn('lyric', 'Add a lyric', 'Add a lyric to this note') + '</div>';
    }
    t += fill(p, s, x);
    if (!TOUCH) t += '<div class=keys>↑↓ pitch · Shift ↑↓ octave · ←→ next note · 2–7 length · . dot · Del · Esc</div>';
    show(t, () => rectOf(findHead(sel)));
    rings();
    if (adding) { const i = pop.querySelector('.ly input'); if (i) i.focus(); }
  }

  async function openBarCard(bar) {
    sel = null; card = 'bar'; cardBar = bar; adding = false; rings();
    try { await need(bar); } catch (err) { return offline(); }
    if (card === 'bar' && cardBar === bar) showBarCard();
  }
  function showBarCard() {
    const v = views[cardBar]; if (!v) return closePop();
    const said = D.notes[cardBar] || [];
    let t = `<div class=hd><b>Bar ${esc(v.number || cardBar + 1)}</b>${btn('close', '×', 'Close (Esc)')}</div>`;
    if (v.flagged || said.length) {
      const what = said.join('; ') || 'the reader was unsure of this bar';
      t += `<div class=notice>${esc(what[0].toUpperCase() + what.slice(1))}. Compare it with the original.` +
           (v.flagged ? `<div class=r>${btn('checked', 'It is right: mark as checked', 'Take the orange off this bar')}</div>` : '') + '</div>';
    }
    for (const p of v.parts) {
      if (v.parts.length > 1) t += `<div class=part>${esc(p.name)}</div>`;
      for (const s of p.staves) for (const x of s.voices) t += fill(p, s, x);
    }
    if (v.words.length) t += '<div class=part>Words</div>' + v.words.map(w =>
      `<div class=r><input value="${esc(w.text)}" aria-label="Words" data-words='${JSON.stringify({part: w.part, index: w.index})}'></div>`).join('');
    t += `<p class=small>${TOUCH ? 'Tap' : 'Click'} a note in the new score to change it.</p>`;
    show(t, () => { const b = document.querySelector(`#right .b[data-bar="${cardBar}"]`) || document.querySelector(`#left .b[data-bar="${cardBar}"]`);
                    return b && b.getBoundingClientRect(); });
  }

  function showTexts(t) {
    sel = null; card = 'texts'; cardBar = null; rings();
    const F = [['title', 'Title'], ['subtitle', 'Subtitle'], ['composer', 'Composer'], ['lyricist', 'Lyricist (left, under the title)']];
    show(`<div class=hd><b>Title &amp; credits</b>${btn('close', '×', 'Close (Esc)')}</div>` +
         F.map(([k, name]) => `<label class=f>${name}<input data-text="${k}" value="${esc(t[k] || '')}"></label>`).join('') +
         '<p class=small>Empty a field to leave it off the score.</p>', () => $('texts').getBoundingClientRect());
  }
  $('texts').onclick = async () => { try { showTexts(await (await fetch(`/${E.job}/texts`)).json()); } catch (err) { offline(); } };

  function wire() {
    pop.querySelectorAll('[data-k]').forEach(b => b.onclick = () => act(b.dataset.k));
    pop.querySelectorAll('.ly').forEach(row => {
      const inp = row.querySelector('input'), tog = row.querySelectorAll('[data-syl]');
      const go = () => {
        const [before, after] = [...tog].map(b => b.getAttribute('aria-pressed') === 'true');
        lyric(row.dataset.verse, inp.value, before && after ? 'middle' : before ? 'end' : after ? 'begin' : 'single');
      };
      inp.onchange = go;
      tog.forEach(b => b.onclick = () => { b.setAttribute('aria-pressed', b.getAttribute('aria-pressed') !== 'true'); go(); });
    });
    pop.querySelectorAll('[data-words]').forEach(inp => inp.onchange = () =>
      send([{op: 'words', bar: cardBar, ...JSON.parse(inp.dataset.words), text: inp.value}]));
    pop.querySelectorAll('[data-text]').forEach(inp => inp.onchange = () => send([{op: 'text', field: inp.dataset.text, text: inp.value}]));
  }
  function lyric(number, text, syllabic) {
    if (card !== 'note' || !sel) return;
    send([{op: 'lyric', ...sel, number, text, syllabic}]);
  }

  function act(k) {   // a button of the card, or its key
    if (k === 'close') return closePop();
    if (busy) return;
    if (card === 'bar') { if (k === 'checked') send([{op: 'checked', bar: cardBar}]); return; }
    if (card !== 'note' || !sel) return;
    const h = findHead(sel), f = h && views[sel.bar] && locate(views[sel.bar], sel);
    if (!f) return;
    const {p, n, head} = f, at = {...sel}, P = n.pitch, L = head;
    const pitch = (step, alter, octave) => send([{op: 'pitch', ...at, step, alter: Math.max(-2, Math.min(2, alter)), octave: Math.max(0, Math.min(9, octave))}]);
    if ((k === 'up' || k === 'down') && P) {
      const i = STEPS.indexOf(P.step) + (k === 'up' ? 1 : -1), step = STEPS[(i + 7) % 7];
      pitch(step, keyAlter(p.key || 0, step), P.octave + (i > 6 ? 1 : i < 0 ? -1 : 0));
    } else if ((k === 'oup' || k === 'odown') && P) {
      pitch(P.step, P.alter, P.octave + (k === 'oup' ? 1 : -1));
    } else if (k.startsWith('acc') && P) {
      const want = +k.slice(3), now = h[8] ? h[9] : P.alter;   // as the score on screen shows it
      if (want !== now) pitch(P.step, P.alter + want - now, P.octave);
    } else if (k.startsWith('len-') && !n.grace) {
      if (k.slice(4) !== L.type) send([{op: 'length', ...at, note: L.note, type: k.slice(4), dots: L.dots}]);
    } else if (k === 'dot' && !n.grace) {
      send([{op: 'length', ...at, note: L.note, type: L.type, dots: L.dots ? 0 : 1}]);
    } else if (k === 'delete' && !n.rest) {
      if (n.chord) sel = {...sel, note: L.note};   // (the chord's head stays where it was)
      send([{op: 'delete', ...at}]);
    } else if (k === 'note' && n.rest) {
      send([{op: 'note', ...at}]);
    } else if (k === 'chord' && P) {
      const i = STEPS.indexOf(P.step) + 2, step = STEPS[i % 7];
      send([{op: 'chord', ...at, step, alter: keyAlter(p.key || 0, step), octave: P.octave + (i >= 7 ? 1 : 0)}]);
    } else if (k === 'lyric') {
      adding = true; showNote();
    }
  }
  function next(dir) {   // the next note along the staff: the nearest in height in the next column
    const S = D.scores[score], cur = findHead(sel); if (!cur) return;
    const mine = shown(), cx = cur[1] + cur[3] / 2, cy = cur[2] + cur[4] / 2, X = h => h[1] + h[3] / 2;
    const later = h => dir > 0 ? h[6] > cur[6] || h[6] === cur[6] && X(h) > cx + 1 : h[6] < cur[6] || h[6] === cur[6] && X(h) < cx - 1;
    const cand = S.heads.filter(h => h[5] === cur[5] && h[11] === cur[11] && mine.has(h[6]) && later(h));
    if (!cand.length) return;
    cand.sort((a, b) => dir * (a[6] - b[6] || X(a) - X(b)));
    const col = cand.filter(h => h[6] === cand[0][6] && Math.abs(X(h) - X(cand[0])) < 1);
    col.sort((a, b) => Math.abs(a[2] + a[4] / 2 - cy) - Math.abs(b[2] + b[4] / 2 - cy));
    selectNote(col[0]);
  }
  editKey = e => {
    if (!card || e.altKey || e.ctrlKey || e.metaKey) return false;
    if (e.key === 'Escape') { closePop(); return true; }
    if (card !== 'note' || e.target.closest('input,select,textarea')) return false;
    const k = e.key;
    if (k === 'ArrowUp' || k === 'ArrowDown') act(e.shiftKey ? (k === 'ArrowUp' ? 'oup' : 'odown') : k === 'ArrowUp' ? 'up' : 'down');
    else if (k === 'ArrowLeft' || k === 'ArrowRight') next(k === 'ArrowRight' ? 1 : -1);
    else if (k === 'Delete' || k === 'Backspace') act('delete');
    else if (k === '.') act('dot');
    else if (/^[2-7]$/.test(k)) act('len-' + LENS.find(l => l[2] === +k)[0]);
    else return false;
    e.preventDefault();
    return true;
  };
  editClick = e => {
    const h = near(e);
    if (h) { selectNote(h); return true; }
    const b = e.target.closest('.b');
    if (b) { pick = +b.dataset.bar; mark('pick', pick); say(pick); openBarCard(pick); return true; }
    closePop();
    return false;
  };
  editGoTo = bar => openBarCard(bar);
  afterDraw = () => {
    if (card === 'note' && !findHead(sel)) return closePop();
    if (card === 'bar' && !shown().has(cardBar)) return closePop();
    rings(); place();
  };

  async function send(ops) {
    if (busy) return;
    busy = true; $('busy').hidden = false;
    try {
      const bar = card === 'note' ? sel.bar : card === 'bar' ? cardBar : null;
      const r = await fetch(`/${E.job}/edit`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ops, bar, panel: card === 'texts' ? 'texts' : null, have: Object.keys(images)})});
      const a = await r.json();
      if (a.error) { state(a.error, true); return; }
      a.scores.forEach(s => s.pages.forEach(p => { if (p.img) images[p.id] = p.img; else p.img = images[p.id]; }));
      D.scores = a.scores; D.notes = a.notes; undoable = a.undo; $('undo').disabled = !undoable;
      dirty = true; state('Unsaved changes', true);
      views = {}; if (a.bar) views[a.bar.bar] = a.bar;
      if (a.key !== undefined) $('key').value = a.key === null ? '' : String(a.key);
      scoreButtons(); draw();
      if (card === 'note') showNote(); else if (card === 'bar') showBarCard(); else if (card === 'texts' && a.texts) showTexts(a.texts);
    } catch (err) { offline(); }
    finally { busy = false; $('busy').hidden = true; }
  }
  $('undo').onclick = () => send([{op: 'undo'}]);
  $('key').onchange = () => send([{op: 'key', key: $('key').value === '' ? null : +$('key').value}]);
  async function save(copy) {
    const name = prompt(copy ? 'Name of the copy' : 'Save as', copy ? E.name + ' (copy)' : E.name);
    if (!name) return;
    try {
      const a = await (await fetch(`/${E.job}/save`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name, copy})})).json();
      if (a.error) return state(a.error, true);
      E.name = a.name; E.saved = true; dirty = false; state('Saved in ' + a.folder);
    } catch (err) { offline(); }
  }
  $('save').onclick = () => E.saved && !dirty ? state('Saved, no changes since') : E.saved ? quickSave() : save(false);
  async function quickSave() {
    try {
      const a = await (await fetch(`/${E.job}/save`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: E.name, copy: false})})).json();
      if (a.error) return state(a.error, true);
      dirty = false; state('Saved in ' + a.folder);
    } catch (err) { offline(); }
  }
  $('saveas').onclick = () => save(true);
  $('pdf').onclick = () => open(`/${E.job}/pdf`, '_blank');
  $('print').onclick = () => {
    const f = Object.assign(document.createElement('iframe'), {style: 'position:fixed;width:0;height:0;border:0', src: `/${E.job}/pdf`});
    f.onload = () => setTimeout(() => { try { f.contentWindow.focus(); f.contentWindow.print(); } catch (err) { open(`/${E.job}/pdf`, '_blank'); } }, 400);
    document.body.append(f); setTimeout(() => f.remove(), 120000);
  };
}
</script>
</html>
"""
