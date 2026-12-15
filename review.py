"""The review page: each page of the original beside the new score, to check one against the
other by eye. Pointing at a bar lights it up on both sides.

The new score is shown as it is in the PDF made. Its pages need not break where the
original's do, so beside each original page stand the new pages that hold its bars, with
the lines that belong to another original page faded.

Served by the app (musicpdf.py), the page also edits: a bar picked opens its notes, words
and lyrics to change (edit.py makes the changes), the title and credits too; the new score
is engraved again after each change, and the result can be saved (library.py).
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
        out.append({"name": what, "key": engrave.key_name(key), "pages": pages,
                    "bars": [[page, round(x), round(y), round(w), round(h)] for page, x, y, w, h in boxes]})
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
body.editing main{margin-right:min(30rem,45vw)}
h2{font-size:.85rem;font-weight:600;color:var(--muted);margin:0 0 .4rem}
.sheet{position:relative;background:#fff;margin-bottom:1rem;box-shadow:0 1px 4px rgba(0,0,0,.3)}
.sheet img{display:block;width:100%;height:auto}
.b{position:absolute;border-radius:3px;cursor:pointer}
.b.unsure{background:rgba(255,152,0,.17)} .b.hot{background:rgba(26,115,232,.2)} .b.pick{outline:2.5px solid #1a73e8}
.fade{position:absolute;left:0;right:0;background:rgba(255,255,255,.78);pointer-events:none}
#ed{position:fixed;z-index:4;top:0;right:0;bottom:0;width:min(30rem,45vw);background:var(--bar);border-left:1px solid var(--line);
 overflow:auto;padding:.8rem 1rem 2rem;box-shadow:-2px 0 8px rgba(0,0,0,.15)}
#ed h3{margin:.1rem 0 .5rem;font-size:1.05rem;display:flex;justify-content:space-between;align-items:center;gap:.5rem}
#ed h4{margin:.9rem 0 .2rem;font-size:.92rem} #ed h5{margin:.5rem 0 .2rem;font-size:.85rem;font-weight:600;color:var(--muted)}
#ed .fill{font-weight:400} #ed .fill.off{color:var(--warn);font-weight:600}
.row{display:flex;flex-wrap:wrap;align-items:center;gap:.25rem;padding:.3rem 0;border-top:1px solid var(--line)}
.row.chord{border-top:none;padding-top:0;padding-left:1.4rem}
.row .what{min-width:3.2rem;font-size:.85rem;color:var(--muted)} .row.red .what{color:var(--warn)}
.row .ly{flex-basis:100%;display:flex;gap:.25rem;align-items:center;padding-left:3.45rem}
.row .ly input{flex:1;min-width:6rem}
.small{font-size:.85rem;color:var(--muted)} .tiny{padding:.15rem .45rem;font-size:.85rem}
.notice{background:rgba(255,152,0,.13);border-radius:8px;padding:.5rem .7rem;margin:.3rem 0 .6rem}
.err{color:var(--warn)}
label.f{display:block;margin:.5rem 0} label.f input{display:block;width:100%;margin-top:.15rem}
#busy{position:fixed;z-index:5;left:50%;top:.6rem;transform:translateX(-50%);background:var(--on);color:var(--bar);
 border-radius:999px;padding:.2rem .9rem;font-size:.88rem}
@media (max-width:44rem){main{grid-template-columns:1fr;gap:.2rem;padding:.6rem} header{padding:.4rem .6rem;gap:.35rem .5rem}
 h1{display:none} button{padding:.35rem .6rem} #where{min-width:5.6rem} #info{min-height:0} #info:not(.unsure){font-size:.8rem}
 body.editing main{margin-right:0;padding-bottom:58vh}
 #ed{top:auto;left:0;width:auto;height:56vh;border-left:none;border-top:1px solid var(--line);box-shadow:0 -2px 8px rgba(0,0,0,.2)}}
@media print{header,#ed,#busy{display:none}}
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
<aside id=ed hidden aria-label="Edit"></aside>
<div id=busy hidden>Updating the score…</div>
<script id=data type=application/json>__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent), $ = id => document.getElementById(id), E = D.edit;
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let unsure = [];
const pageOf = {}; D.pages.forEach((p, n) => p.bars.forEach(b => pageOf[b[0]] = n));
const HINT = (matchMedia('(hover:none)').matches ? 'Tap a bar to find it in the other score.' : 'Point at a bar to find it on the other side. Arrow keys turn the page.') +
  (E ? ' Pick a bar to correct it.' : '');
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
addEventListener('keydown', e => {
  if (e.altKey || e.ctrlKey || e.metaKey || e.target.closest('input,select,textarea')) return;
  if (e.key === 'ArrowLeft') turn(page - 1); if (e.key === 'ArrowRight') turn(page + 1);
  if (e.key === 'Escape' && E) closeEditor();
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
  if (E) openBar(bar);
}
$('unsure').onclick = () => {
  const after = pick !== null ? pick : Math.min(...D.pages[page].bars.map(b => b[0]), Infinity) - 1;
  const shown = unsure.filter(i => i in pageOf), to = shown.find(i => i > after) ?? shown[0];
  if (to !== undefined) goTo(to);
};
document.querySelector('main').addEventListener('pointerover', e => {
  const b = e.target.closest('.b'); mark('hot', b ? +b.dataset.bar : null); say(b ? +b.dataset.bar : pick); });
document.querySelector('main').addEventListener('click', e => {
  const b = e.target.closest('.b');
  if (E && b) { pick = +b.dataset.bar; mark('pick', pick); say(pick); openBar(pick); return; }
  pick = b && +b.dataset.bar !== pick ? +b.dataset.bar : null; mark('pick', pick); say(pick); });
scoreButtons(); draw();

// ------------------------------------------------------------ editing (served by the app)
if (E) {
  const STEPS = ['C', 'D', 'E', 'F', 'G', 'A', 'B'], ALTERS = [[-2, '\\u266d\\u266d'], [-1, '\\u266d'], [0, ''], [1, '\\u266f'], [2, '\\u266f\\u266f']];
  const TYPES = [['whole', 'whole'], ['half', 'half'], ['quarter', 'quarter'], ['eighth', '8th'], ['16th', '16th'], ['32nd', '32nd'], ['64th', '64th']];
  const SYL = [['single', 'word'], ['begin', 'word-'], ['middle', '-syl-'], ['end', '-end']];
  let view = null, dirty = false, busy = false, undoable = 0;
  const images = {};   // page id -> picture, so an edit's reply need not send pages that did not change
  D.scores.forEach(s => s.pages.forEach(p => images[p.id] = p.img));
  document.body.classList.add('edit');
  $('tools').hidden = false;
  setInterval(() => fetch('/ping').catch(() => {}), 10000);   // the app stays open while this page is
  addEventListener('beforeunload', e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  const state = (text, warn) => { $('state').textContent = text; $('state').className = warn ? 'warn' : ''; };
  state(E.saved ? 'Saved' : 'Not saved yet');
  $('key').innerHTML = `<option value="">as the original (${esc(E.src)})</option>` +
    E.keys.map(([f, name]) => `<option value="${f}">${esc(name)}</option>`).join('');
  $('key').value = E.key === null ? '' : String(E.key);
  const sel = (opts, value, label) => `<select aria-label="${label}">` +
    opts.map(([v, t]) => `<option value="${v}"${String(v) === String(value) ? ' selected' : ''}>${esc(t)}</option>`).join('') + '</select>';

  async function send(ops) {
    if (busy) return;
    busy = true; $('busy').hidden = false;
    try {
      const r = await fetch(`/${E.job}/edit`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ops, bar: view ? view.bar : null, panel: view ? 'bar' : ($('ed').hidden ? null : 'texts'),
                              have: Object.keys(images)})});
      const a = await r.json();
      if (a.error) { state(a.error, true); if (view) openBar(view.bar); return; }
      a.scores.forEach(s => s.pages.forEach(p => { if (p.img) images[p.id] = p.img; else p.img = images[p.id]; }));
      D.scores = a.scores; D.notes = a.notes; undoable = a.undo; $('undo').disabled = !undoable;
      dirty = true; state('Unsaved changes', true);
      if (a.key !== undefined) $('key').value = a.key === null ? '' : String(a.key);
      scoreButtons(); draw();
      if (a.bar) showBar(a.bar); else if (a.texts) showTexts(a.texts);
    } catch (err) { state('Could not reach musicPDF: is it still open?', true); }
    finally { busy = false; $('busy').hidden = true; }
  }
  window.closeEditor = () => { $('ed').hidden = true; document.body.classList.remove('editing'); view = null; };
  async function openBar(i) {
    try { showBar(await (await fetch(`/${E.job}/bar/${i}`)).json()); }
    catch (err) { state('Could not reach musicPDF: is it still open?', true); }
  }
  window.openBar = openBar;
  const beats = q => { const w = Math.floor(q + 1e-9), f = q - w; const fr = {0.25: '\\u00bc', 0.5: '\\u00bd', 0.75: '\\u00be'}[Math.round(f * 4) / 4];
    return Math.abs(f) < 1e-6 ? String(w) : (fr ? (w ? w : '') + fr : q.toFixed(2)); };

  function showBar(v) {
    view = v; $('ed').hidden = false; document.body.classList.add('editing');
    const notes = D.notes[v.bar] || [];
    let h = `<h3>Bar ${esc(v.number || v.bar + 1)} <button class=tiny onclick="closeEditor()" aria-label="Close">Close</button></h3>`;
    if ($('key').value !== '')
      h += `<p class=small>Notes as written in the original (${esc(E.src)}); the new key follows them.</p>`;
    if (v.flagged || notes.length)
      h += `<div class=notice>${esc(notes.join('; ') || 'the reader was unsure of this bar')}. Compare it with the original` +
           (v.flagged ? `; when it is right: <button class=tiny data-op='{"op":"checked"}'>Mark as checked</button>` : '.') + '</div>';
    for (const p of v.parts) {
      if (v.parts.length > 1) h += `<h4>${esc(p.name)}</h4>`;
      const verses = [...new Set(p.staves.flatMap(s => s.voices.flatMap(x => x.notes.flatMap(n => n.lyrics.map(l => l.number)))))].sort();
      for (const s of p.staves) for (const x of s.voices) {
        const off = x.expected !== null && Math.abs(x.length - x.expected) > 1e-6;
        h += `<h5>${p.staves.length > 1 ? 'Staff ' + s.staff + ' · ' : ''}voice ${esc(x.voice)} <span class="fill${off ? ' off' : ''}">· ` +
             (x.expected === null ? beats(x.length) + ' beats' : `${beats(x.length)} of ${beats(x.expected)} beats`) + '</span></h5>';
        for (const n of x.notes) h += row(p.part, n, verses, s.clef);
      }
    }
    const words = v.words;
    h += '<h4>Words in this bar</h4>' + (words.length ? words.map(w =>
      `<div class=row><input value="${esc(w.text)}" aria-label="Words" data-words='${JSON.stringify({part: w.part, index: w.index})}'></div>`).join('')
      : '<p class=small>None.</p>');
    h += '<p class=small>Each change redraws the new score. Lengths that no longer fill the bar show in red above. ' +
         'Larger changes: download the MusicXML file and open it in any notation app.</p>';
    $('ed').innerHTML = h;
    wire();
  }
  function row(part, n, verses, clef) {
    const at = JSON.stringify({part, bar: view.bar, note: n.note});
    const len = sel(TYPES, n.type, 'Length') + sel([[0, ''], [1, '.'], [2, '..']], n.dots, 'Dots');
    let h = `<div class="row${n.chord ? ' chord' : ''}${n.unsure ? ' red' : ''}" data-at='${at}'>`;
    if (n.rest) {
      h += `<span class=what>rest</span>` + (n.whole_bar ? '<span class=small>whole bar</span> ' : '') + len +
           `<button class=tiny data-act=note title="Make this rest a note">note</button>`;
    } else {
      const p = n.pitch || {step: 'C', alter: 0, octave: 4};
      h += `<span class=what>${n.chord ? '+ chord' : n.grace ? 'grace' : 'note'}</span>` +
           sel(STEPS.map(s => [s, s]), p.step, 'Note') + sel(ALTERS, p.alter, 'Sharp or flat') +
           sel([1, 2, 3, 4, 5, 6, 7].map(o => [o, o]), p.octave, 'Octave');
      if (!n.chord) h += len + (n.tuplet ? ` <span class=small>(${esc(n.tuplet)})</span>` : '');
      if (!n.chord) h += `<button class=tiny data-act=chord title="Add a note to this chord">+</button>`;
      h += `<button class=tiny data-act=delete title="${n.chord ? 'Remove this note from the chord' : 'Delete (it becomes a rest, so the beat stays)'}">\\u2715</button>`;
      if (!n.chord && !n.grace) {
        const own = Object.fromEntries(n.lyrics.map(l => [l.number, l]));
        const vs = verses.length ? verses : [];
        for (const num of vs) {
          const l = own[num] || {text: '', syllabic: 'single'};
          h += `<div class=ly><span class=small>${vs.length > 1 ? 'verse ' + esc(num) : 'lyric'}</span>` +
               `<input value="${esc(l.text)}" data-lyric="${esc(num)}" aria-label="Lyric">` + sel(SYL, l.syllabic, 'Joined to') + '</div>';
        }
        if (!vs.length) h += `<button class=tiny data-act=lyric title="Add a lyric to this note">lyric</button>`;
      }
    }
    return h + '</div>';
  }
  function wire() {
    $('ed').querySelectorAll('[data-op]').forEach(b => b.onclick = () => send([Object.assign(JSON.parse(b.dataset.op), {bar: view.bar})]));
    $('ed').querySelectorAll('.row[data-at]').forEach(r => {
      const at = JSON.parse(r.dataset.at), s = r.querySelectorAll(':scope > select');
      const pitch = () => ({step: s[0].value, alter: +s[1].value, octave: +s[2].value});
      if (s.length >= 3) for (const k of [0, 1, 2]) s[k].onchange = () => send([{op: 'pitch', ...at, ...pitch()}]);
      const lenSel = r.querySelector(':scope > select[aria-label=Length]'), dotSel = r.querySelector(':scope > select[aria-label=Dots]');
      if (lenSel) lenSel.onchange = dotSel.onchange = () => send([{op: 'length', ...at, type: lenSel.value, dots: +dotSel.value}]);
      r.querySelectorAll('[data-act]').forEach(b => b.onclick = () => {
        const act = b.dataset.act;
        if (act === 'chord') { const p = pitch(), k = STEPS.indexOf(p.step) + 2;   // a third above
          send([{op: 'chord', ...at, step: STEPS[k % 7], alter: 0, octave: p.octave + (k >= 7 ? 1 : 0)}]); }
        else if (act === 'lyric') { b.replaceWith(Object.assign(document.createElement('div'), {className: 'ly',
          innerHTML: '<span class=small>lyric</span><input data-lyric="1" aria-label="Lyric">' + sel(SYL, 'single', 'Joined to')})); wire(); r.querySelector('[data-lyric]').focus(); }
        else send([{op: act, ...at}]);
      });
      r.querySelectorAll('.ly').forEach(ly => {
        const inp = ly.querySelector('input'), syl = ly.querySelector('select');
        inp.onchange = syl.onchange = () => send([{op: 'lyric', ...at, number: inp.dataset.lyric, text: inp.value, syllabic: syl.value}]);
      });
    });
    $('ed').querySelectorAll('[data-words]').forEach(inp => inp.onchange = () =>
      send([{op: 'words', bar: view.bar, ...JSON.parse(inp.dataset.words), text: inp.value}]));
  }
  function showTexts(t) {
    view = null; $('ed').hidden = false; document.body.classList.add('editing');
    const F = [['title', 'Title'], ['subtitle', 'Subtitle'], ['composer', 'Composer'], ['lyricist', 'Lyricist (left, under the title)']];
    $('ed').innerHTML = '<h3>Title &amp; credits <button class=tiny onclick="closeEditor()">Close</button></h3>' +
      F.map(([k, name]) => `<label class=f>${name}<input data-text="${k}" value="${esc(t[k] || '')}"></label>`).join('') +
      '<p class=small>Empty a field to leave it off the score.</p>';
    $('ed').querySelectorAll('[data-text]').forEach(inp => inp.onchange = () => send([{op: 'text', field: inp.dataset.text, text: inp.value}]));
  }
  $('texts').onclick = async () => showTexts(await (await fetch(`/${E.job}/texts`)).json());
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
    } catch (err) { state('Could not reach musicPDF: is it still open?', true); }
  }
  $('save').onclick = () => E.saved && !dirty ? state('Saved, no changes since') : E.saved ? quickSave() : save(false);
  async function quickSave() {
    const a = await (await fetch(`/${E.job}/save`, {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: E.name, copy: false})})).json();
    if (a.error) return state(a.error, true);
    dirty = false; state('Saved in ' + a.folder);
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
