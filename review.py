"""The review page: each page of the original beside the new score, to check one against the
other by eye. Pointing at a bar lights it up on both sides.

The new score is shown as it is in the PDF made. Its pages need not break where the
original's do, so beside each original page stand the new pages that hold its bars, with
the lines that belong to another original page faded.
"""
import html, json

from PIL import Image

import audit, engrave

DPI = 150   # sharp when a page fills half a screen


def build(f: audit.Facts, title: str = "") -> str:
    """The review page (self-contained HTML); "" when there is no original to show."""
    if not f.page_files:
        return ""
    k = DPI / 300
    pages = []
    for n, file in enumerate(f.page_files, 1):
        im = Image.open(file).convert("L")
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        bars = [[st.measure, round(st.left * k), round(s.staves[0][0] * k),
                 round((st.right - st.left) * k), round((s.staves[-1][1] - s.staves[0][0]) * k)]
                for s in f.book.systems if s.sheet == n for st in s.stacks]
        pages.append({"img": audit._png(im), "w": im.width, "h": im.height, "bars": bars})
    scores = []
    for eng, key, what in ((f.transposed, f.dst_key, "New key"), (f.as_read, f.src_key, "Same key as the original")):
        if eng is None:
            continue
        pics, boxes = audit.engraved_pages(eng, DPI)
        scores.append({"name": what, "key": engrave.key_name(key),
                       "pages": [{"img": audit._png(p), "w": p.width, "h": p.height} for p in pics],
                       "bars": [[page, round(x), round(y), round(w), round(h)] for page, x, y, w, h in boxes]})
    notes: dict[int, list[str]] = {}
    for i in sorted(f.unsure):
        notes.setdefault(i, []).append("the reader was unsure of this bar")
    for i, n in f.lost.items():
        notes.setdefault(i, []).append(f"{n} note{'' if n == 1 else 's'} could not be placed in the new score")
    for i, what in (f.result.wrong if f.result else {}).items():
        notes.setdefault(i, []).append("not transposed exactly: " + "; ".join(what))
    data = {"pages": pages, "scores": scores, "notes": notes}
    return (PAGE.replace("__TITLE__", html.escape(title or "musicPDF"))
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/")))


PAGE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Review · __TITLE__</title>
<style>
:root{--fg:#1d1d1f;--muted:#5f6368;--bg:#eceff1;--bar:#fff;--line:#d5d9dd;--on:#1a73e8;--unsure:#b06000}
@media (prefers-color-scheme:dark){:root{--fg:#e8eaed;--muted:#a5abb1;--bg:#17181a;--bar:#25262a;--line:#3c4043;--on:#8ab4f8;--unsure:#fdba5c}}
*{box-sizing:border-box}
body{font:15px/1.45 system-ui;margin:0;color:var(--fg);background:var(--bg)}
header{position:sticky;top:0;z-index:2;background:var(--bar);border-bottom:1px solid var(--line);padding:.55rem 1rem;
 display:flex;flex-wrap:wrap;gap:.45rem 1rem;align-items:center}
h1{font-size:1rem;margin:0;max-width:16rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
button{font:inherit;color:inherit;background:none;border:1px solid var(--line);border-radius:7px;padding:.3rem .75rem;cursor:pointer}
button:disabled{opacity:.4;cursor:default} button:focus-visible{outline:2px solid var(--on);outline-offset:1px}
.group{display:flex;align-items:center;gap:.4rem}
.seg button{border-radius:0;margin-left:-1px} .seg button:first-child{border-radius:7px 0 0 7px;margin:0} .seg button:last-child{border-radius:0 7px 7px 0}
.seg{gap:0} .seg [aria-pressed=true]{background:var(--on);border-color:var(--on);color:var(--bar)}
#where{font-variant-numeric:tabular-nums;min-width:6.5rem;text-align:center}
#info{flex-basis:100%;margin:0;color:var(--muted);font-size:.9rem;min-height:1.3em} #info.unsure{color:var(--unsure)}
main{display:grid;grid-template-columns:1fr 1fr;gap:1rem;padding:.8rem 1rem 3rem;max-width:120rem;margin:auto}
h2{font-size:.85rem;font-weight:600;color:var(--muted);margin:0 0 .4rem}
.sheet{position:relative;background:#fff;margin-bottom:1rem;box-shadow:0 1px 4px rgba(0,0,0,.3)}
.sheet img{display:block;width:100%;height:auto}
.b{position:absolute;border-radius:3px;cursor:pointer}
.b.unsure{background:rgba(255,152,0,.17)} .b.hot{background:rgba(26,115,232,.2)} .b.pick{outline:2.5px solid #1a73e8}
.fade{position:absolute;left:0;right:0;background:rgba(255,255,255,.78);pointer-events:none}
@media (max-width:44rem){main{grid-template-columns:1fr;gap:.2rem;padding:.6rem} header{padding:.4rem .6rem;gap:.35rem .5rem}
 h1{display:none} button{padding:.35rem .6rem} #where{min-width:5.6rem} #info{min-height:0} #info:not(.unsure){font-size:.8rem}}
</style>
<header>
 <h1 title="__TITLE__">__TITLE__</h1>
 <div class=group><button id=prev aria-label="Previous page">&larr;</button><span id=where></span><button id=next aria-label="Next page">&rarr;</button></div>
 <div class="group seg" id=which role=group aria-label="Show the new score in"></div>
 <button id=unsure></button>
 <p id=info aria-live=polite></p>
</header>
<main><section><h2>Original</h2><div id=left></div></section><section><h2 id=rname></h2><div id=right></div></section></main>
<script id=data type=application/json>__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent), $ = id => document.getElementById(id);
const unsure = Object.keys(D.notes).map(Number).sort((a, b) => a - b);
const pageOf = {}; D.pages.forEach((p, n) => p.bars.forEach(b => pageOf[b[0]] = n));
const HINT = (matchMedia('(hover:none)').matches ? 'Tap a bar to find it in the other score.' : 'Point at a bar to find it on the other side. Arrow keys turn the page.') + (unsure.length ? ' Bars the reader was unsure of are orange.' : '');
let page = 0, score = 0, pick = null;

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
    const el = sheet(p, ours); el.firstChild.alt = `New score, page ${q + 1}`;
    if (above.length) fade(el, p, 0, (Math.max(...above.map(b => b[2] + b[4])) + top) / 2);
    if (below.length) fade(el, p, (Math.min(...below.map(b => b[2])) + bottom) / 2, p.h);
    return el;
  }));
  if (!P.bars.length) $('right').textContent = 'No music was read on this page.';
  mark('pick', pick); say(pick);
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
function turn(n) { if (n >= 0 && n < D.pages.length) { page = n; pick = null; draw(); scrollTo(0, 0); } }
$('prev').onclick = () => turn(page - 1); $('next').onclick = () => turn(page + 1);
addEventListener('keydown', e => { if (e.altKey || e.ctrlKey || e.metaKey) return;
  if (e.key === 'ArrowLeft') turn(page - 1); if (e.key === 'ArrowRight') turn(page + 1); });
D.scores.forEach((s, n) => {
  if (D.scores.length < 2) return;
  const b = document.createElement('button'); b.textContent = s.name; b.title = s.key; b.setAttribute('aria-pressed', n === score);
  b.onclick = () => { score = n; [...$('which').children].forEach((c, m) => c.setAttribute('aria-pressed', m === n)); draw(); };
  $('which').append(b);
});
$('unsure').hidden = !unsure.length; $('unsure').textContent = `Next unsure bar (${unsure.length})`;
$('unsure').onclick = () => {
  const after = pick !== null ? pick : Math.min(...D.pages[page].bars.map(b => b[0]), Infinity) - 1;
  const shown = unsure.filter(i => i in pageOf), to = shown.find(i => i > after) ?? shown[0];
  if (to === undefined) return;
  page = pageOf[to]; pick = to; draw();
  document.querySelector(`#left .b[data-bar="${to}"]`).scrollIntoView({block: 'center'});
};
document.querySelector('main').addEventListener('pointerover', e => {
  const b = e.target.closest('.b'); mark('hot', b ? +b.dataset.bar : null); say(b ? +b.dataset.bar : pick); });
document.querySelector('main').addEventListener('click', e => {
  const b = e.target.closest('.b'); pick = b && +b.dataset.bar !== pick ? +b.dataset.bar : null; mark('pick', pick); say(pick); });
draw();
</script>
</html>
"""
