#!/usr/bin/env python3
"""musicPDF: read a sheet-music PDF, then transpose it and/or make practice tracks.

PDF -> erase guitar chord diagrams -> Audiveris (OMR) -> chord-symbol OCR ->
MusicXML repairs -> our transposer and engraver: transposed PDF (+ MusicXML to edit) and/or plain-piano
practice tracks (WAV, our own piano) of the whole piece or just its main line.

Bars the reader was unsure of (rhythm that doesn't add up, or notes Audiveris itself
had low confidence in) are printed in red and listed.

  ./musicpdf.py song.pdf --key Am --direction down    # to C major / A minor -> song_-7.pdf
  ./musicpdf.py song.pdf --semitones 3                # up 3 semitones -> song_+3.pdf
  ./musicpdf.py song.pdf --track both --speed 80      # practice tracks in the original key
  ./musicpdf.py song.pdf --key Am --track main        # both: transposed PDF + its track
  ./musicpdf.py song.pdf --semitones 2 --audit        # + song_+2_review.html, song_+2_audit.html
  ./musicpdf.py --serve                               # web page at http://localhost:8771
  ./musicpdf.py --app                                 # the web page as an app: opens the browser,
                                                      # quits once the page has been closed
"""
import argparse, json, os, re, secrets, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV_PY = HERE / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
if VENV_PY.exists() and Path(sys.prefix).resolve() != (HERE / ".venv").resolve():
    # Run inside the project venv made by setup.sh / setup.ps1.
    if os.name == "nt":  # no real exec on Windows
        sys.exit(subprocess.call([str(VENV_PY), *sys.argv]))
    os.execv(VENV_PY, [str(VENV_PY), *sys.argv])
for _stream in (sys.stdout, sys.stderr):  # key names have ♯ and ♭; Windows pipes default to cp1252
    if _stream is not None and hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(HERE))
import audio, chords, edit, fixup, library, omr, photos, review  # noqa: E402
import audit as audit_page  # noqa: E402
from engrave import KEYS, engrave, first_key, key_name, parse_key, semitones_between  # noqa: E402


@dataclass
class Options:
    semitones: int | None = None   # transpose by this many semitones...
    key: int | None = None         # ...or into this key signature (sharps +, flats -)
    direction: str = "closest"     # with key: closest, up or down
    tracks: tuple[str, ...] = ()   # practice tracks: "full" and/or "main"
    speed: float = 100             # practice track tempo, percent

    @property
    def transpose(self) -> bool:
        return self.semitones is not None or self.key is not None


@dataclass
class Result:
    pdf: bytes                     # the score: transposed if asked, else as read
    musicxml: bytes                # the same score as MusicXML, to edit in any notation app
    flagged: list[int] = field(default_factory=list)  # bar numbers to check by eye
    chords: int = 0
    xml: bytes = b""               # the repaired score before transposing (for more tracks)
    semitones: int = 0
    from_key: int = 0
    to_key: int = 0
    tracks: dict[str, bytes] = field(default_factory=dict)  # "full"/"main" -> WAV
    audit: str = ""                # before/after page (HTML), line by line, if asked for
    review: str = ""               # the original's pages beside the new ones (HTML); none for MusicXML input
    review_data: dict = field(default_factory=dict)   # what that page shows (review.data), for the app's editor


def process(src: Path, opts: Options, progress=None, keep: Path | None = None, audit: bool = False,
            title: str = "") -> Result:
    """Read `src` (PDF, a photo or scan of one page, or MusicXML to skip reading) and make
    what `opts` asks for.
    `progress(fraction, message)` reports how far along the whole run is (0..1).
    `keep`: folder to save intermediate files in (page images, Audiveris output,
    the repaired untransposed score.musicxml) for inspection or hand correction.
    `audit`: also make the check pages (original, as read, transposed; see audit.py and
    review.py), headed `title` (the file's name by default)."""
    if opts.semitones is not None and not -12 <= opts.semitones <= 12:
        raise ValueError("semitones must be between -12 and 12")
    # Share of the whole run each stage takes (measured on an 8-page scanned song).
    stages = {"prepare": (0.00, 0.03), "omr": (0.03, 0.74), "chords": (0.74, 0.89)}
    stages["engrave"] = (0.89, 0.93) if opts.tracks else (0.89, 1.00)
    stages["tracks"] = (0.93, 1.00)

    def stage(name):
        lo, hi = stages[name]
        return lambda f, msg: progress and progress(lo + (hi - lo) * f, msg)

    title = title or src.stem
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if keep:
            keep.mkdir(parents=True, exist_ok=True)
            tmp = keep
        book = None
        if src.suffix.lower() in photos.IMAGE_TYPES:
            src = photos.to_pdf([src], tmp / f"{src.stem}.pdf")
        if src.suffix.lower() in (".mxl", ".musicxml", ".xml"):
            xml, flagged, n = src, [], 0
        else:
            stage("prepare")(0, "Preparing the pages")
            read = omr.run_own if os.environ.get("MUSICPDF_READER") == "own" else omr.run
            book = read(src, tmp, stage("omr"))
            stage("chords")(0, "Reading chord names")
            found = chords.detect(book, stage("chords"))
            tree, flagged = fixup.fix(book, found)
            xml, n = tmp / "score.musicxml", len(found)
            tree.write(xml, encoding="UTF-8", xml_declaration=True)
        if xml.suffix.lower() == ".mxl":
            xml_bytes = ET.tostring(fixup.load_xml(xml).getroot(), encoding="UTF-8", xml_declaration=True)
            xml = tmp / "score.musicxml"
            xml.write_bytes(xml_bytes)
        src_key = first_key(xml)
        to_key = opts.key if opts.key is not None else None
        if opts.key is not None:
            semitones = semitones_between(src_key, opts.key, opts.direction)
        else:
            semitones = opts.semitones or 0
        stage("engrave")(0, "Transposing and engraving" if opts.transpose else "Engraving")
        out = engrave(xml, semitones, to_key)
        result = Result(out.pdf, out.xml, flagged, n, xml.read_bytes(), semitones, src_key, out.to_key)
        if audit:
            stage("engrave")(0.9, "Making the before/after check")
            facts = audit_page.gather(tmp, xml, out if opts.transpose else None, book, flagged,
                                      semitones, src_key, result.to_key)
            result.audit = audit_page.build(facts, title)
            result.review_data = review.data(facts)
            result.review = review.page(result.review_data, title) if result.review_data else ""
        for i, mode in enumerate(opts.tracks):
            stage("tracks")(i / len(opts.tracks), f"Making the {'whole-piece' if mode == 'full' else 'main-line'} track")
            result.tracks[mode] = audio.render(result.xml, semitones, mode, "wav", opts.speed, to_key)
    if progress:
        progress(1.0, "Done")
    return result


# ---------------------------------------------------------------- web UI

KEY_OPTIONS = "".join(f'<option value="{f}"{" selected" if f == 0 else ""}>{key_name(f)}</option>' for f in KEYS)

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>musicPDF</title><link rel=manifest href=/manifest.json><link rel=icon href=/icon.png>
<link rel=apple-touch-icon href=/icon.png><meta name=apple-mobile-web-app-capable content=yes>
<meta name=mobile-web-app-capable content=yes><meta name=theme-color content="#1a73e8">
<style>
:root{color-scheme:light dark;--fg:#1d1d1f;--muted:#5f6368;--track:#e8eaed;--fill:#1a73e8;--warn:#b3261e;--bg:#fff;--box:#f6f8fa}
@media (prefers-color-scheme:dark){:root{--fg:#e8eaed;--muted:#9aa0a6;--track:#3c4043;--fill:#8ab4f8;--warn:#f28b82;--bg:#202124;--box:#292a2d}}
body{font:16px system-ui;max-width:34rem;margin:3rem auto;padding:0 1rem;line-height:1.5;color:var(--fg);background:var(--bg)}
input,button,select{font:inherit}button{padding:.5rem 1.2rem;margin-top:.8rem}
fieldset{border:1px solid var(--track);border-radius:8px;margin:.8rem 0;padding:.4rem .9rem .7rem;background:var(--box)}
legend{font-weight:600;padding:0 .3rem}
a{color:inherit;text-decoration:underline;text-decoration-color:var(--muted);text-underline-offset:.15em}
a:hover{text-decoration-color:currentColor}
.opt{margin:.35rem 0 .35rem 1.6rem}.opt label{margin-right:.8rem}
.off{opacity:.45;pointer-events:none}
input[type=number]{width:4.5rem}
.note,#msg{color:var(--muted);font-size:.9rem}.warn{color:var(--warn)}
.bar{height:14px;background:var(--track);border-radius:7px;overflow:hidden;margin:1.2rem 0 .4rem}
#fill{height:100%;width:0;background:var(--fill);transition:width .6s ease}
#pct{font-variant-numeric:tabular-nums;font-weight:600}
.tracks{border-top:1px solid var(--track);margin-top:1rem;padding-top:.6rem}
.go{display:inline-block;background:var(--fill);color:var(--bg);text-decoration:none;border-radius:7px;padding:.45rem 1.1rem;margin-right:.4rem}
.row{display:flex;gap:.5rem;align-items:center;flex-wrap:wrap}.row button{margin:.2rem 0}
audio{width:100%;margin:.3rem 0}
#phone{margin-top:2rem}#qr svg{width:180px;height:180px;background:#fff;padding:8px;border-radius:8px}
#phoneurl{word-break:break-all}
.tabs{display:flex;gap:.3rem;margin:.6rem 0 1rem}.tabs button{margin:0;border:1px solid var(--track);background:none;
 border-radius:7px;padding:.35rem 1.1rem;color:inherit;cursor:pointer}
.tabs [aria-selected=true]{background:var(--fill);color:var(--bg);border-color:var(--fill)}
.item{border-top:1px solid var(--track);padding:.6rem 0}.item .row{flex-wrap:wrap;gap:.4rem}
.item .row button,.item .row a{margin:.2rem 0;padding:.25rem .7rem;font:inherit;font-size:.9rem;border:1px solid var(--track);
 border-radius:6px;background:none;color:inherit;text-decoration:none;cursor:pointer}
#pick{border:2px dashed var(--track);border-radius:10px;padding:.6rem .9rem .5rem;margin:.4rem 0 .8rem}
#pick.over{border-color:var(--fill);background:var(--box)}#pick .row button{margin:.5rem 0 .2rem}
#addf{background:none;color:inherit;border:1px solid var(--muted);border-radius:7px}
#pages{list-style:none;padding:0;margin:.5rem 0 0;display:grid;grid-template-columns:repeat(auto-fill,minmax(6.4rem,1fr));gap:.6rem}
#pages:empty{display:none}
#pages li{border:1px solid var(--track);border-radius:8px;background:var(--box);padding:.3rem;text-align:center;font-size:.85rem}
#pages img,#pages .doc{width:100%%;aspect-ratio:3/4;object-fit:contain;border-radius:4px;display:block;background:var(--bg)}
#pages .doc{display:grid;place-items:center;font-weight:700;color:var(--muted);overflow-wrap:anywhere;font-size:.8rem;background:var(--bg)}
#pages .n{font-weight:600;margin-top:.2rem}
#pages .acts{display:flex;justify-content:center;gap:.25rem}
#pages .acts button{margin:.2rem 0 0;padding:0;border:1px solid var(--track);border-radius:6px;background:none;color:inherit;cursor:pointer;
 min-width:2.2rem;min-height:2.2rem}#pages .acts button:disabled{opacity:.3}
@media (max-width:40rem){body{margin:1.2rem auto}button{padding:.7rem 1.4rem}input[type=file]{max-width:100%}}
</style>
<h2>musicPDF</h2>
<p class=note>Put in a sheet-music PDF; get it transposed, practice tracks of it, or both.</p>
<div class=tabs role=tablist><button id=tnew role=tab aria-selected=true>New</button><button id=tsaved role=tab aria-selected=false>Saved</button></div>
<div id=psaved hidden><div id=lib></div><p class=note id=libroot></p></div>
<div id=pnew>
<form id=f>
<div id=pick><b>Sheet music</b> <span class=note>a PDF, photos of the pages, or MusicXML</span>
<div class=row><button type=button id=addf>Choose files</button></div>
<input type=file id=ffile multiple accept="application/pdf,.pdf,.mxl,.musicxml,.xml,image/*,.heic" hidden>
<ol id=pages></ol><p class=note id=pickmsg>Photos are added one after another as pages 1, 2, 3&hellip; Put them in order below.</p></div>
<fieldset><legend><label><input type=checkbox name=transpose id=tr checked> Transpose</label></legend>
 <div id=trbox>
 <div><label><input type=radio name=how value=key checked> To key</label></div>
 <div class=opt id=bykey><select name=key>__KEYS__</select>
  <select name=direction><option value=closest>closest</option><option value=up>up</option><option value=down>down</option></select></div>
 <div><label><input type=radio name=how value=semitones> By semitones</label></div>
 <div class="opt off" id=bysemi><input type=number name=semitones value=0 min=-12 max=12> <span class=note>(+ up, &minus; down)</span></div>
 </div></fieldset>
<fieldset><legend><label><input type=checkbox name=tracks id=tk> Practice tracks</label> <span class=note>(plain piano)</span></legend>
 <div id=tkbox class=off>
 <div class=opt><label><input type=checkbox name=full checked> Whole piece</label>
  <label><input type=checkbox name=main checked> Main line only</label></div>
 <div class=opt>Speed <input type=number name=speed value=100 min=10 max=300 step=5>%%</div>
 </div></fieldset>
<button id=b>Go</button></form>
<div id=prog hidden><div class=bar><div id=fill></div></div><span id=pct>0%%</span> <span id=msg></span></div>
<div id=out></div>
<p class=note>The music is read from the page, so check the result: <i>Review &amp; edit</i> shows each
page of the original next to the new score, and there you can correct notes, lyrics and the title. Bars the reader
was unsure of are printed in <span class=warn>red</span>. <i>Save</i> keeps a score (edits and all) under <i>Saved</i>,
to print or open again. Photos work best taken straight on, the page flat and evenly lit.</p>
</div>
<fieldset id=phone hidden><legend>Use it from your phone</legend>
 <p class=note>Your phone opens this page over your Wi-Fi; this computer does the work, so musicPDF must be
 open here. Only devices with the link (it holds a secret key) get in.</p>
 <div id=phoneoff><button id=phoneon>Turn on</button></div>
 <div id=phoneonbox hidden><div id=qr></div>
  <p>Scan the code with the phone's camera, or open <a id=phoneurl></a>.
  Then <i>Share &rarr; Add to Home Screen</i> (iPhone) or <i>&#8942; &rarr; Add to Home screen</i> (Android) for an app icon.</p>
  <p class=note>If the computer asks whether to let Python or musicPDF use the network, allow it (private networks).</p>
  <button id=phonestop>Turn off</button></div>
</fieldset>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function left(sec) { return sec < 60 ? 'under a minute left' : 'about ' + Math.round(sec / 60) + ' min left'; }
function sync() {
  $('trbox').classList.toggle('off', !$('tr').checked);
  $('tkbox').classList.toggle('off', !$('tk').checked);
  const byKey = document.querySelector('input[name=how]:checked').value === 'key';
  $('bykey').classList.toggle('off', !byKey); $('bysemi').classList.toggle('off', byKey);
}
document.querySelectorAll('#f input').forEach(i => i.addEventListener('change', sync)); sync();
// The pages to read, in order. Each pick adds to them: a phone's camera (Take Photo) gives one
// photo a time (and calls every one image.jpg), so a score of several pages is built up page by page.
const pages = [];
let urls = [];
const isDoc = f => /\\.(pdf|mxl|musicxml|xml)$/i.test(f.name) || /pdf|xml/.test(f.type);
function addFiles(list) {
  let msg = '';
  for (const f of list) {
    if (isDoc(f)) {
      if (pages.length) msg = 'A PDF or MusicXML file is read on its own, so it took the place of what was here.';
      pages.length = 0;
    } else if (pages.length && isDoc(pages[0])) {
      msg = 'The photos took the place of the file: a score is one PDF, or photos of its pages.';
      pages.length = 0;
    }
    pages.push(f);
  }
  showPages(msg);
}
function showPages(msg) {
  urls.forEach(u => URL.revokeObjectURL(u)); urls = [];
  const photo = pages.length > 0 && !isDoc(pages[0]), n = pages.length;
  $('pages').innerHTML = pages.map((f, i) => {
    let pic = '<div class=doc>' + esc(f.name) + '</div>';
    if (!isDoc(f)) { const u = URL.createObjectURL(f); urls.push(u); pic = '<img alt="Page ' + (i + 1) + '" src="' + u + '">'; }
    const kind = isDoc(f) ? (/xml$/i.test(f.name) ? 'MusicXML' : 'PDF') : 'Page ' + (i + 1);
    const mv = photo && n > 1 ? '<button type=button data-mv="' + i + ',-1"' + (i ? '' : ' disabled') + ' aria-label="Move earlier" title="Earlier">&#9664;</button>' +
      '<button type=button data-mv="' + i + ',1"' + (i < n - 1 ? '' : ' disabled') + ' aria-label="Move later" title="Later">&#9654;</button>' : '';
    return '<li>' + pic + '<div class=n>' + kind + '</div><div class=acts>' + mv +
      '<button type=button data-rm="' + i + '" aria-label="Remove ' + kind + '" title="Remove">&#10005;</button></div></li>';
  }).join('');
  $('pages').querySelectorAll('img').forEach(im => im.onerror = () => im.replaceWith(Object.assign(document.createElement('div'), {className: 'doc', textContent: im.alt})));
  $('addf').textContent = n ? 'Add files' : 'Choose files';
  $('pickmsg').textContent = msg || (photo ? (n === 1 ? '1 page' : n + ' pages, read in this order') + '. Add the next page, or press Go.' :
    n ? '' : 'Photos are added one after another as pages 1, 2, 3\u2026 Put them in order below.');
}
$('addf').onclick = () => $('ffile').click();
$('ffile').onchange = e => { addFiles([...e.target.files]); e.target.value = ''; };
$('pages').onclick = e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.rm !== undefined) pages.splice(+b.dataset.rm, 1);
  else { const [i, d] = b.dataset.mv.split(',').map(Number); [pages[i], pages[i + d]] = [pages[i + d], pages[i]]; }
  showPages();
};
document.addEventListener('dragover', e => { e.preventDefault(); $('pick').classList.add('over'); });
document.addEventListener('dragleave', e => { if (!e.relatedTarget) $('pick').classList.remove('over'); });
document.addEventListener('drop', e => { e.preventDefault(); $('pick').classList.remove('over'); if (!$('pnew').hidden) addFiles([...e.dataTransfer.files]); });
const ext = f => ((f.name.match(/\\.[a-z0-9]+$/i) || [])[0] || '.' + (f.type.split('/')[1] || 'jpg').replace('jpeg', 'jpg')).toLowerCase();
function scanName() {   // a camera's own name for a photo says nothing about the music
  const first = pages[0].name.replace(/\\.[^.]*$/, '');
  if (!/^(image|img|photo|pxl|dsc|scan|screenshot)[-_ ]?\\d*$/i.test(first)) return first;
  return 'Scan ' + new Date().toLocaleString(undefined, {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
}
setInterval(() => fetch('/ping').catch(() => {}), 10000);  // the app quits a while after the page is closed
function showPhone(p) {
  if (!p.local) return;
  $('phone').hidden = false; $('phoneoff').hidden = p.on; $('phoneonbox').hidden = !p.on;
  if (p.on) { $('qr').innerHTML = p.svg; $('phoneurl').href = p.url; $('phoneurl').textContent = p.url; }
  if (p.error) $('phoneoff').insertAdjacentHTML('beforeend', '<p class=warn>' + esc(p.error) + '</p>');
}
const phone = on => { const b = new FormData(); b.append('on', on ? '1' : ''); return fetch('/phone', {method: 'POST', body: b}).then(r => r.json()).then(showPhone); };
fetch('/phone').then(r => r.json()).then(showPhone).catch(() => {});
$('phoneon').onclick = () => phone(true); $('phonestop').onclick = () => phone(false);
const label = (mode, speed) => (mode === 'full' ? 'Whole piece' : 'Main line') + (speed != 100 ? ' at ' + speed + '%%' : '');
function player(job, key) {
  const [mode, speed] = key.split('-'), url = '/' + job + '/audio/' + key + '.wav';
  return '<p>' + label(mode, speed) + ' &middot; <a href="' + url + '?download=1">download</a></p><audio controls preload=none src="' + url + '"></audio>';
}
$('f').onsubmit = async e => {
  e.preventDefault();
  const fd = new FormData($('f'));
  if (!pages.length) { $('out').innerHTML = '<p class=warn>Add the sheet music first: a PDF, photos of its pages, or a MusicXML file.</p>'; return; }
  if (isDoc(pages[0])) fd.append('file', pages[0], pages[0].name);
  else { pages.forEach((f, i) => fd.append('file', f, 'page-' + String(i + 1).padStart(2, '0') + ext(f))); fd.append('name', scanName()); }
  if (!$('tr').checked && !$('tk').checked) { $('out').innerHTML = '<p class=warn>Choose Transpose, Practice tracks, or both.</p>'; return; }
  if ($('tk').checked && !fd.get('full') && !fd.get('main')) { $('out').innerHTML = '<p class=warn>Pick at least one practice track.</p>'; return; }
  $('b').disabled = true; $('prog').hidden = false; $('out').innerHTML = '';
  $('fill').style.width = '0'; $('pct').textContent = '0%%'; $('msg').textContent = 'Uploading';
  let job;
  try { job = (await (await fetch('/run', {method: 'POST', body: fd})).json()).job; }
  catch (err) { $('out').innerHTML = '<p class=warn>Upload failed: ' + esc(err) + '</p>'; $('b').disabled = false; return; }
  const t0 = Date.now();
  const poll = async () => {
    let s;
    try { s = await (await fetch('/status/' + job)).json(); } catch { return setTimeout(poll, 2000); }
    const sec = (Date.now() - t0) / 1000;
    $('fill').style.width = (s.pct * 100).toFixed(1) + '%%';
    $('pct').textContent = Math.floor(s.pct * 100) + '%%';
    $('msg').textContent = s.msg + (s.pct > 0.08 && !s.done ? ' \\u00b7 ' + left(sec * (1 - s.pct) / s.pct) : '');
    if (s.error) { $('out').innerHTML = '<p class=warn>Failed: ' + esc(s.error) + '</p>'; $('b').disabled = false; return; }
    if (!s.done) return setTimeout(poll, 1000);
    let html = '<p><b>Done</b> in ' + Math.round(sec) + ' s' + (s.chords ? ', ' + s.chords + ' chord symbols' : '') + '.</p>';
    if (s.flagged.length) html += '<p class=warn>Check bar' + (s.flagged.length > 1 ? 's ' : ' ') + s.flagged.join(', ') + ' (in red).</p>';
    if (s.transposed) {
      const n = s.semitones;
      html += '<p>' + esc(s.from_key) + ' &rarr; <b>' + esc(s.to_key) + '</b> (' + (n > 0 ? '+' : n < 0 ? '&minus;' : '') + Math.abs(n) + ' semitone' + (Math.abs(n) === 1 ? '' : 's') + ')</p>' +
        '<p><a href="/' + job + '/pdf" target=_blank>Open transposed PDF</a> &middot; <a href="/' + job + '/musicxml">MusicXML file</a>' +
        ' &middot; <a href="/' + job + '/audit" target=_blank>line-by-line check</a></p>';
    } else {
      html += '<p class=note>Key: ' + esc(s.from_key) + ' (not transposed) &middot; <a href="/' + job + '/pdf" target=_blank>score as read</a> &middot; <a href="/' + job + '/musicxml">MusicXML file</a>' +
        ' &middot; <a href="/' + job + '/audit" target=_blank>line-by-line check</a></p>';
    }
    if (s.review) html += '<p><a class=go href="/' + job + '/review" target=_blank>Review &amp; edit</a> <span class=note>each original page next to the new score; correct what was misread</span></p>';
    html += '<p><button id=savebtn>Save</button> <span class=note id=savemsg>keeps it under <i>Saved</i>, to print or open again</span></p>';
    html += '<div class=tracks><b>Practice tracks</b> <span class=note>(plain piano' + (s.transposed ? ', in the new key' : '') + ')</span><div id=players>' +
      Object.keys(s.audio).filter(k => s.audio[k].state === 'ready').map(k => '<div id="p-' + k + '">' + player(job, k) + '</div>').join('') +
      '</div><div class=row>Make another: <label>speed <input type=number id=speed value=100 min=10 max=300 step=5>%%</label>' +
      '<button data-mode=full>Whole piece</button><button data-mode=main>Main line</button></div></div>';
    $('out').innerHTML = html;
    document.querySelectorAll('[data-mode]').forEach(btn => btn.onclick = () => track(job, btn.dataset.mode));
    $('savebtn').onclick = async () => {
      const name = prompt('Save as', s.name + (s.transposed ? ' (' + s.to_key.split(' / ')[0] + ')' : ''));
      if (!name) return;
      try {
        const a = await (await fetch('/' + job + '/save', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name})})).json();
        $('savemsg').innerHTML = a.error ? '<span class=warn>' + esc(a.error) + '</span>' : 'Saved in ' + esc(a.folder);
      } catch (err) { $('savemsg').innerHTML = '<span class=warn>Could not save: ' + esc(err) + '</span>'; }
    };
    $('b').disabled = false;
  };
  poll();
};
function tab(saved) {
  $('pnew').hidden = saved; $('psaved').hidden = !saved;
  $('tnew').setAttribute('aria-selected', !saved); $('tsaved').setAttribute('aria-selected', saved);
  if (saved) library();
}
$('tnew').onclick = () => tab(false); $('tsaved').onclick = () => tab(true);
async function library() {
  let d;
  try { d = await (await fetch('/library')).json(); }
  catch (err) { $('lib').innerHTML = '<p class=warn>Could not load the saved scores.</p>'; return; }
  $('tsaved').textContent = 'Saved (' + d.items.length + ')';
  $('libroot').textContent = 'Saved scores are kept in ' + d.root + ' (a folder each, with the PDF and MusicXML).';
  if (!d.items.length) { $('lib').innerHTML = '<p class=note>Nothing saved yet: after a run, choose <i>Save</i>, or save from <i>Review &amp; edit</i>.</p>'; return; }
  $('lib').innerHTML = d.items.map(it => {
    const u = '/library/' + encodeURIComponent(it.id);
    return '<div class=item data-id="' + esc(it.id) + '"><div><b>' + esc(it.name) + '</b> <span class=note>' + esc(it.key || '') +
      (it.transposed ? ' (from ' + esc(it.from_key) + ')' : '') + ' &middot; ' + esc(new Date(it.modified * 1000).toLocaleString()) +
      (it.unsure ? ' &middot; <span class=warn>' + it.unsure + ' bar' + (it.unsure > 1 ? 's' : '') + ' to check</span>' : '') + '</span></div><div class=row>' +
      (it.reviewable ? '<button data-a=open>Review &amp; edit</button>' : '') +
      '<a href="' + u + '/pdf" target=_blank>PDF</a><button data-a=print>Print</button><a href="' + u + '/musicxml">MusicXML</a>' +
      '<button data-a=copy>Make a copy</button><button data-a=delete>Delete</button></div></div>';
  }).join('');
  document.querySelectorAll('#lib [data-a]').forEach(b => b.onclick = () => libAct(b.closest('.item').dataset.id, b.dataset.a));
}
async function libAct(id, a) {
  const u = '/library/' + encodeURIComponent(id);
  if (a === 'print') return printPdf(u + '/pdf');
  if (a === 'delete' && !confirm('Delete this saved score? Its folder goes too.')) return;
  if (a === 'open') {
    const w = open('about:blank', '_blank');   // (opened now, while the click allows it)
    const d = await (await fetch(u + '/open', {method: 'POST'})).json();
    if (d.job && w) w.location = '/' + d.job + '/review'; else if (d.job) location = '/' + d.job + '/review';
    else { if (w) w.close(); alert(d.error); }
    return;
  }
  const d = await (await fetch(u + '/' + a, {method: 'POST'})).json();
  if (d.error) alert(d.error);
  library();
}
function printPdf(url) {
  const f = Object.assign(document.createElement('iframe'), {style: 'position:fixed;width:0;height:0;border:0', src: url});
  f.onload = () => setTimeout(() => { try { f.contentWindow.focus(); f.contentWindow.print(); } catch (err) { open(url, '_blank'); } }, 400);
  document.body.append(f); setTimeout(() => f.remove(), 120000);
}
fetch('/library').then(r => r.json()).then(d => $('tsaved').textContent = 'Saved (' + d.items.length + ')').catch(() => {});
async function track(job, mode) {
  const speed = Math.round(Number($('speed').value) || 100), key = mode + '-' + speed, id = 'p-' + key;
  if (!$(id)) $('players').insertAdjacentHTML('beforeend', '<div id="' + id + '"></div>');
  $(id).innerHTML = '<p class=note>' + label(mode, speed) + ': rendering...</p>';
  const body = new FormData(); body.append('mode', mode); body.append('speed', speed);
  await fetch('/audio/' + job, {method: 'POST', body});
  const poll = async () => {
    const a = ((await (await fetch('/status/' + job)).json()).audio || {})[key];
    if (!a || a.state === 'working' || a.state === 'queued') return setTimeout(poll, 1000);
    $(id).innerHTML = a.state === 'error' ? '<p class=warn>' + label(mode, speed) + ' failed: ' + esc(a.error) + '</p>' : player(job, key);
  };
  poll();
}
</script>""".replace("%%", "%").replace("__KEYS__", KEY_OPTIONS)


def serve(port: int, app: bool = False):
    """The web page. `app`: on a free port, open it in the browser, and quit once no page
    has been open for a few minutes and nothing is running (the desktop launcher)."""
    from email.parser import BytesParser
    from email.policy import HTTP
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    jobs: dict[str, dict] = {}
    one_at_a_time = threading.Lock()  # a run is a heavy job; never stack two

    def run_audio(job: dict, key: str, mode: str, speed: float):
        job["audio"][key] = {"state": "queued"}
        try:
            with one_at_a_time:
                job["audio"][key] = {"state": "working"}
                r = job["result"]
                data = audio.render(r.xml, r.semitones, mode, "wav", speed, r.to_key if job["opts"].transpose else None)
            job["audio"][key] = {"state": "ready", "data": data}
        except Exception as e:
            job["audio"][key] = {"state": "error", "error": str(e) or type(e).__name__}

    def run(job: dict, src: Path, opts: Options):
        def progress(f, msg):
            job.update(pct=f, msg=msg)
        try:
            if one_at_a_time.locked():
                job["msg"] = "Waiting for the previous run to finish"
            with one_at_a_time:
                job["msg"] = "Getting the pages ready"
                r = process(src, opts, progress, audit=True, title=job["name"])
            for mode, data in r.tracks.items():
                job["audio"][f"{mode}-{opts.speed:g}"] = {"state": "ready", "data": data}
            job["review_data"] = r.review_data
            job["result"] = r
        except Exception as e:  # shown on the page
            job["error"] = str(e) or type(e).__name__
        finally:
            shutil.rmtree(src.parent, ignore_errors=True)
            job["done"] = True

    # ------------------------------------------------ editing and saving (review page, Saved tab)
    def rebuild(job: dict):
        """Engrave the job's score again after a change: the PDF, the transposed MusicXML,
        the review's new score; the audit page is made again when next asked for."""
        r, opts = job["result"], job["opts"]
        with tempfile.TemporaryDirectory() as t:
            x = Path(t) / "score.musicxml"
            x.write_bytes(r.xml)
            src = first_key(x)
            semis = semitones_between(src, opts.key, opts.direction) if opts.key is not None else (opts.semitones or 0)
            out = engrave(x, semis, opts.key)
            facts = audit_page.gather(Path(t), x, out if opts.transpose else None, None, r.flagged, semis, src, out.to_key)
        r.pdf, r.musicxml, r.semitones, r.from_key, r.to_key = out.pdf, out.xml, semis, src, out.to_key
        r.audit = ""
        job["facts"] = facts
        if job.get("review_data"):
            job["review_data"]["scores"] = review.scores(facts, job.setdefault("images", {}))
            job["review_data"]["notes"] = review.notes(facts)
        job["audio"] = {}   # (tracks of the old score)

    def edit_info(token: str, job: dict) -> dict:
        r, opts = job["result"], job["opts"]
        return {"job": token, "name": job["name"], "saved": bool(job.get("saved")),
                "keys": [[f, key_name(f)] for f in KEYS], "key": r.to_key if opts.transpose else None,
                "src": key_name(r.from_key)}

    def do_edit(job: dict, body: dict) -> dict:
        r, opts = job["result"], job["opts"]
        history = job.setdefault("history", [])
        with job.setdefault("lock", threading.Lock()):
            before = (r.xml, list(r.flagged), (opts.key, opts.semitones, opts.direction))
            ops = body.get("ops") or []
            undo = any(op.get("op") == "undo" for op in ops)
            if undo:
                if not history:
                    return {"error": "Nothing to undo."}
                r.xml, flagged, (opts.key, opts.semitones, opts.direction) = history.pop()
                r.flagged[:] = flagged
            else:
                changes = [op for op in ops if op.get("op") != "key"]
                try:
                    xml = edit.apply(r.xml, changes) if changes else r.xml
                except (edit.EditError, KeyError, ValueError, TypeError) as e:
                    return {"error": f"That change could not be made: {e}"}
                r.xml = xml
                for op in changes:
                    if op.get("op") == "checked" and int(op["bar"]) + 1 in r.flagged:
                        r.flagged.remove(int(op["bar"]) + 1)
                for op in ops:
                    if op.get("op") == "key":
                        opts.key = None if op.get("key") is None else int(op["key"])
                        opts.semitones = None
                history.append(before)
                del history[:-50]
            try:
                rebuild(job)
            except Exception as e:   # (the change made a score the engraver cannot draw)
                r.xml, flagged, (opts.key, opts.semitones, opts.direction) = before
                r.flagged[:] = flagged
                if not undo:
                    history.pop()
                rebuild(job)
                return {"error": f"That change could not be engraved ({e or type(e).__name__}); undone."}
        have = set(body.get("have") or [])
        scores = [dict(sc, pages=[dict(pg, img=None) if pg["id"] in have else pg for pg in sc["pages"]])
                  for sc in job["review_data"].get("scores", [])]
        out = {"scores": scores, "notes": job["review_data"].get("notes", {}), "undo": len(history),
               "key": r.to_key if opts.transpose else None}
        if body.get("bar") is not None:
            out["bar"] = edit.bar(r.xml, int(body["bar"]), r.flagged)
        elif body.get("panel") == "texts" or any(op.get("op") == "text" for op in ops):
            out["texts"] = edit.texts(r.xml)
        return out

    def save(job: dict, name: str, copy: bool) -> dict:
        r, opts = job["result"], job["opts"]
        name = " ".join(name.split())[:120]
        if not name:
            return {"error": "Give it a name."}
        meta = {"title": edit.texts(r.xml)["title"], "source": job.get("source", job["name"]),
                "transposed": opts.transpose, "key": key_name(r.to_key), "from_key": key_name(r.from_key),
                "semitones": r.semitones, "flagged": r.flagged, "reviewable": bool(job.get("review_data")),
                "opts": {"key": opts.key, "semitones": opts.semitones, "direction": opts.direction}}
        files = {"pdf": r.pdf, "musicxml": r.musicxml, "score": r.xml,
                 "originals": (job.get("review_data") or {}).get("pages")}
        try:
            it = library.save(name, files, meta, None if copy else job.get("saved"))
        except OSError as e:
            return {"error": f"Could not save: {e}"}
        job.update(saved=it["id"], name=name)
        job.setdefault("source", meta["source"])
        return {"id": it["id"], "name": name, "folder": it["folder"]}

    def open_saved(item_id: str) -> str | None:
        got = library.load(item_id)
        if got is None:
            return None
        it, files = got
        o = it.get("opts") or {}
        opts = Options(semitones=o.get("semitones"), key=o.get("key"), direction=o.get("direction", "closest"))
        r = Result(files["pdf"], files["musicxml"], list(it.get("flagged") or []), 0, files["score"],
                   it.get("semitones", 0))
        token = secrets.token_urlsafe(8)
        job = {"pct": 1.0, "msg": "Done", "name": it["name"], "source": it.get("source", it["name"]), "done": True,
               "audio": {}, "opts": opts, "result": r, "saved": it["id"],
               "review_data": {"pages": files["originals"]} if files["originals"] else {}}
        rebuild(job)
        jobs[token] = job
        return token

    def disposition(how: str, name: str) -> str:
        """A download's name in any alphabet (RFC 6266), with a plain one for old browsers."""
        plain = name.encode("ascii", "replace").decode().replace('"', "'").replace("\\", "_")
        return f"{how}; filename=\"{plain}\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}"

    seen = [time.monotonic()]  # last request from a page
    # Phone access: a second listener on the local network, open only with the key
    # (kept in phone.key so a phone's home-screen icon keeps working next time).
    phone: dict = {"server": None, "url": "", "error": ""}

    def phone_on():
        if phone["server"]:
            return
        key = PHONE_KEY.read_text().strip() if PHONE_KEY.exists() else secrets.token_urlsafe(12)
        try:
            srv = None
            for port in range(PHONE_PORT, PHONE_PORT + 10):  # the usual port, unless it is taken
                try:
                    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
                    break
                except OSError:
                    continue
            if srv is None:
                raise OSError("no free port")
        except OSError as e:
            phone["error"] = f"Couldn't open a network port for the phone: {e}"
            return
        PHONE_KEY.write_text(key)
        srv.key = key
        phone.update(server=srv, error="", url=f"http://{lan_address()}:{srv.server_address[1]}/?k={key}")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print("phone link:", phone["url"].split("?")[0], flush=True)

    def phone_off():
        if phone["server"]:
            phone["server"].shutdown()
            phone["server"].server_close()
        phone.update(server=None, url="")
        PHONE_KEY.unlink(missing_ok=True)  # old links stop working

    def phone_status(local: bool) -> bytes:
        info = {"local": local, "on": bool(phone["server"]), "error": phone["error"]}
        if local and phone["server"]:
            import segno
            info |= {"url": phone["url"], "svg": segno.make(phone["url"], error="m").svg_inline(scale=4, border=2)}
        return json.dumps(info).encode()

    class H(BaseHTTPRequestHandler):
        cookie = ""

        def _send(self, body: bytes, ctype: str, extra=(), code: int = 200):
            extra = list(extra)
            if ctype.startswith(("audio/", "application/pdf")):
                # A phone's player (iPhone Safari above all) asks for the file in byte ranges and
                # will not play one served whole without its length: a practice track failed there.
                extra.append(("Accept-Ranges", "bytes"))
                got = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
                if code == 200 and got and (got[1] or got[2]):
                    n = len(body)
                    start, end = (int(got[1]), int(got[2] or n - 1)) if got[1] else (max(0, n - int(got[2])), n - 1)
                    end = min(end, n - 1)
                    if start >= n or start > end:
                        code, body = 416, b""
                        extra.append(("Content-Range", f"bytes */{n}"))
                    else:
                        code, body = 206, body[start:end + 1]
                        extra.append(("Content-Range", f"bytes {start}-{end}/{n}"))
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if self.cookie:
                self.send_header("Set-Cookie", self.cookie)
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _allowed(self) -> bool:
            """This computer always; other devices (the phone) only with the key."""
            key = getattr(self.server, "key", None)
            if key is None:
                return True
            query = dict(q.partition("=")[::2] for q in self.path.partition("?")[2].split("&") if q)
            cookies = dict(c.strip().partition("=")[::2] for c in (self.headers.get("Cookie") or "").split(";"))
            if secrets.compare_digest(query.get("k", ""), key):
                self.cookie = f"mpk={key}; Path=/; Max-Age=31536000; SameSite=Strict; HttpOnly"
                return True
            if secrets.compare_digest(cookies.get("mpk", ""), key):
                return True
            self._send("<!doctype html><meta name=viewport content='width=device-width'><p style='font:18px "
                       "system-ui;margin:2rem'>musicPDF: open this from the link or QR code shown on the computer "
                       "(<i>Use it from your phone</i>).".encode(), "text/html; charset=utf-8", code=403)
            return False

        def do_HEAD(self):   # (a player may ask what a file is before fetching it)
            self.do_GET()

        def do_GET(self):
            if not self._allowed():
                return
            seen[0] = time.monotonic()
            path = self.path.split("?")[0].strip("/").split("/")
            if path == ["ping"]:
                self._send(b"ok", "text/plain")
                return
            if path == ["phone"]:
                self._send(phone_status(getattr(self.server, "key", None) is None), "application/json")
                return
            if path == ["icon.png"]:
                self._send((HERE / "icon.png").read_bytes(), "image/png")
                return
            if path == ["manifest.json"]:
                start = f"/?k={self.server.key}" if getattr(self.server, "key", None) else "/"
                self._send(json.dumps({"name": "musicPDF", "short_name": "musicPDF", "start_url": start,
                                       "display": "standalone", "theme_color": "#1a73e8", "background_color": "#ffffff",
                                       "icons": [{"src": "/icon.png", "sizes": "256x256", "type": "image/png"}]}).encode(),
                           "application/manifest+json")
                return
            query = self.path.partition("?")[2]
            if path == ["library"]:
                listing = [{k: it.get(k) for k in ("id", "name", "key", "from_key", "transposed", "modified", "reviewable", "title")}
                           | {"unsure": len(it.get("flagged") or [])} for it in library.items()]
                self._send(json.dumps({"items": listing, "root": str(library.root())}).encode(), "application/json")
                return
            if len(path) == 3 and path[0] == "library" and path[2] in ("pdf", "musicxml"):
                got = library.load(path[1])
                if got is None:
                    self._send(b"That saved score is gone.", "text/plain; charset=utf-8", code=404)
                    return
                it, files = got
                ctype = "application/pdf" if path[2] == "pdf" else "application/vnd.recordare.musicxml+xml"
                self._send(files[path[2]], ctype, [("Content-Disposition", disposition(
                    "inline" if path[2] == "pdf" else "attachment", f'{it["file"]}.{path[2]}'))])
                return
            if len(path) == 3 and path[0] in jobs and jobs[path[0]].get("result") and path[1] == "bar" and path[2].isdigit():
                j = jobs[path[0]]
                try:
                    body = edit.bar(j["result"].xml, int(path[2]), j["result"].flagged)
                except edit.EditError as e:
                    body = {"error": str(e)}
                self._send(json.dumps(body).encode(), "application/json")
                return
            if len(path) == 2 and path[0] in jobs and jobs[path[0]].get("result") and path[1] == "texts":
                self._send(json.dumps(edit.texts(jobs[path[0]]["result"].xml)).encode(), "application/json")
                return
            if len(path) == 2 and path[0] in jobs and path[1] == "review" and jobs[path[0]].get("review_data"):
                j = jobs[path[0]]
                self._send(review.page(j["review_data"], j["name"], edit_info(path[0], j)).encode(), "text/html; charset=utf-8")
                return
            if len(path) == 2 and path[0] in jobs and path[1] == "audit" and jobs[path[0]].get("facts") \
                    and not jobs[path[0]]["result"].audit:
                j = jobs[path[0]]
                j["result"].audit = audit_page.build(j["facts"], j["name"])
            if len(path) == 2 and path[0] == "status" and path[1] in jobs:
                j = jobs[path[1]]
                r = j.get("result")
                status = {k: j[k] for k in ("pct", "msg", "name")} | {
                    "done": j["done"] and r is not None, "error": j.get("error"),
                    "flagged": r.flagged if r else [], "review": bool(j.get("review_data")), "chords": r.chords if r else 0,
                    "transposed": j["opts"].transpose, "semitones": r.semitones if r else 0,
                    "from_key": key_name(r.from_key) if r else "", "to_key": key_name(r.to_key) if r else "",
                    "audio": {k: {"state": a["state"], "error": a.get("error")} for k, a in j["audio"].items()}}
                self._send(json.dumps(status).encode(), "application/json")
            elif (len(path) == 3 and path[0] in jobs and path[1] == "audio"
                  and jobs[path[0]]["audio"].get(path[2].removesuffix(".wav"), {}).get("state") == "ready"):
                key = path[2].removesuffix(".wav")
                disp = "attachment" if "download=1" in query else "inline"
                self._send(jobs[path[0]]["audio"][key]["data"], "audio/wav",
                           [("Content-Disposition", disposition(disp, f'{jobs[path[0]]["name"]}_{key}.wav'))])
            elif len(path) == 2 and path[0] in jobs and path[1] in ("audit", "review") and jobs[path[0]].get("result"):
                self._send(getattr(jobs[path[0]]["result"], path[1]).encode(), "text/html; charset=utf-8")
            elif len(path) == 2 and path[0] in jobs and path[1] in ("pdf", "musicxml") and jobs[path[0]].get("result"):
                j = jobs[path[0]]
                ctype = "application/pdf" if path[1] == "pdf" else "application/vnd.recordare.musicxml+xml"
                disp = "inline" if path[1] == "pdf" else "attachment"
                self._send(getattr(j["result"], path[1]), ctype,
                           [("Content-Disposition", disposition(disp, f'{j["name"]}.{path[1]}'))])
            else:
                self._send(PAGE.encode(), "text/html")

        def do_POST(self):
            if not self._allowed():
                return
            seen[0] = time.monotonic()
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_UPLOAD:
                self._send(json.dumps({"error": "That is too big (over 200 MB)."}).encode(), "application/json", code=413)
                return
            body = self.rfile.read(size)
            path = self.path.split("?")[0].strip("/").split("/")
            if len(path) == 2 and path[0] in jobs and jobs[path[0]].get("result") and path[1] in ("edit", "save"):
                j = jobs[path[0]]
                try:
                    req = json.loads(body or b"{}")
                except ValueError:
                    req = {}
                if path[1] == "edit":
                    if not j.get("review_data"):
                        out = {"error": "This score has no review page to edit from."}
                    else:
                        out = do_edit(j, req)
                else:
                    out = save(j, str(req.get("name") or j["name"]), bool(req.get("copy")))
                self._send(json.dumps(out).encode(), "application/json")
                return
            if len(path) == 3 and path[0] == "library" and path[2] in ("open", "copy", "delete"):
                if path[2] == "open":
                    token = open_saved(path[1])
                    out = {"job": token} if token else {"error": "That saved score is gone."}
                elif path[2] == "copy":
                    it = library.copy(path[1])
                    out = {"id": it["id"], "name": it["name"]} if it else {"error": "That saved score is gone."}
                else:
                    out = {"ok": library.delete(path[1])}
                self._send(json.dumps(out).encode(), "application/json")
                return
            msg = BytesParser(policy=HTTP).parsebytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
            parts = {p.get_param("name", header="content-disposition"): p for p in msg.iter_parts()}
            files = [p for p in msg.iter_parts() if p.get_param("name", header="content-disposition") == "file"]
            field_ = lambda k, d="": parts[k].get_content().strip() if k in parts else d
            if path == ["phone"]:
                if getattr(self.server, "key", None) is None:  # only from this computer
                    phone_on() if field_("on") else phone_off()
                self._send(phone_status(getattr(self.server, "key", None) is None), "application/json")
                return
            if len(path) == 2 and path[0] == "audio" and path[1] in jobs and jobs[path[1]].get("result"):
                mode, speed = field_("mode"), float(field_("speed", "100") or 100)
                key = f"{mode}-{speed:g}"
                if jobs[path[1]]["audio"].get(key, {}).get("state") not in ("queued", "working", "ready"):
                    threading.Thread(target=run_audio, args=(jobs[path[1]], key, mode, speed), daemon=True).start()
                self._send(json.dumps({"key": key}).encode(), "application/json")
                return
            opts = Options()
            if field_("transpose"):
                if field_("how", "key") == "key":
                    opts.key, opts.direction = int(field_("key", "0")), field_("direction", "closest")
                else:
                    opts.semitones = int(field_("semitones", "0") or 0)
            if field_("tracks"):
                opts.tracks = tuple(m for m in ("full", "main") if field_(m))
                opts.speed = float(field_("speed", "100") or 100)
            folder = Path(tempfile.mkdtemp(prefix="musicpdf-"))
            names = [Path(f.get_filename() or "score.pdf") for f in files]
            saved = []
            for i, (f, name) in enumerate(zip(files, names)):
                saved.append(folder / f"in{i:03d}{name.suffix.lower()}")
                saved[-1].write_bytes(f.get_payload(decode=True))
            name, src = names[0], saved[0]
            token = secrets.token_urlsafe(8)
            given = " ".join(field_("name").split())[:80].strip(" ./\\")   # (several photos: the page names them)
            jobs[token] = {"pct": 0.0, "msg": "Starting", "name": given or name.stem, "done": False, "audio": {}, "opts": opts}
            if len(saved) > 1:  # several photos: the pages of one score, in the order chosen
                if not all(p.suffix in photos.IMAGE_TYPES for p in saved):
                    jobs[token] |= {"done": True, "error": "Choose one PDF, or several photos (not a mix)."}
                    shutil.rmtree(folder, ignore_errors=True)
                    self._send(json.dumps({"job": token}).encode(), "application/json")
                    return
                src = saved[0].with_name("photos.pdf")
                try:
                    photos.to_pdf(saved, src)
                except Exception as e:
                    jobs[token] |= {"done": True, "error": str(e)}
                    shutil.rmtree(folder, ignore_errors=True)
                    self._send(json.dumps({"job": token}).encode(), "application/json")
                    return
            threading.Thread(target=run, args=(jobs[token], src, opts), daemon=True).start()
            self._send(json.dumps({"job": token}).encode(), "application/json")

        def log_message(self, fmt, *args):
            if not self.path.startswith(("/status/", "/ping")):  # the page polls these
                super().log_message(fmt, *args)

    server = ThreadingHTTPServer(("127.0.0.1", 0 if app else port), H)
    url = f"http://{'127.0.0.1' if app else 'localhost'}:{server.server_address[1]}"
    print(url, flush=True)
    if PHONE_KEY.exists():  # turned on last time: keep the phone's link working
        phone_on()
    if app:
        import webbrowser
        webbrowser.open(url)

        def quit_when_idle():
            # Background tabs may only ping once a minute, so allow a few minutes.
            while True:
                time.sleep(15)
                busy = any(not j["done"] or any(a["state"] in ("queued", "working") for a in j["audio"].values())
                           for j in jobs.values())
                if not busy and time.monotonic() - seen[0] > APP_IDLE:
                    print("No page open; quitting.", flush=True)
                    os._exit(0)
        threading.Thread(target=quit_when_idle, daemon=True).start()
    server.serve_forever()


APP_IDLE = 180  # seconds without a page before the app quits
PHONE_PORT = 8772  # phone access listens here (fixed, so a home-screen icon keeps working)
PHONE_KEY = HERE / "phone.key"
MAX_UPLOAD = 200 * 2**20


def lan_address() -> str:
    """This computer's address on the local network (the one a phone on the same Wi-Fi
    reaches). Connecting a UDP socket sends nothing; it only picks the interface."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.254.254.254", 1))
        return s.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())
    finally:
        s.close()


def text_bar(f: float, msg: str):
    """One self-updating progress line for the terminal."""
    width = 30
    filled = int(f * width)
    sys.stderr.write(f"\r[{'#' * filled}{'-' * (width - filled)}] {f * 100:3.0f}%  {msg[:60]:<60}")
    if f >= 1:
        sys.stderr.write("\n")
    sys.stderr.flush()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", nargs="?", type=Path, help="sheet-music PDF (or a photo of one page, or MusicXML)")
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--key", help="transpose to this key: Am, Bb, F# major, ... (relative keys share a "
                                   "signature, so Am and C give the same result)")
    how.add_argument("--semitones", type=int, help="transpose by this many semitones (-12..12)")
    ap.add_argument("--direction", choices=("closest", "up", "down"), default="closest",
                    help="with --key: move up, down, or whichever is closer (default)")
    ap.add_argument("--track", choices=("full", "main", "both"),
                    help="practice tracks (plain piano, WAV): the whole piece, the main line, or both")
    ap.add_argument("--speed", type=float, default=100, metavar="PCT", help="practice track speed in percent (default 100)")
    ap.add_argument("-o", "--output", type=Path, metavar="PDF", help="output name (default: next to the input)")
    ap.add_argument("--audit", action="store_true",
                    help="also write NAME_audit.html: each line of the original next to the same bars as read and "
                         "transposed, with a note-by-note check of the transposition; and NAME_review.html: each "
                         "page of the original beside the new score")
    ap.add_argument("--keep", type=Path, metavar="DIR", help="keep intermediate files (incl. score.musicxml) in DIR")
    ap.add_argument("--serve", action="store_true", help="run the web page instead")
    ap.add_argument("--app", action="store_true", help="the web page as an app: open the browser, quit when it is closed")
    ap.add_argument("--port", type=int, default=8771)
    a = ap.parse_args()
    if a.app:
        # Started from a desktop shortcut there is no console (pythonw): log to a file.
        log = open(HERE / "musicpdf.log", "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    if a.serve or a.app:
        serve(a.port, app=a.app)
        sys.exit()
    if not a.input:
        ap.error("give a sheet-music PDF (or --serve)")
    opts = Options(semitones=a.semitones, key=parse_key(a.key) if a.key else None, direction=a.direction,
                   tracks={"both": ("full", "main"), None: ()}.get(a.track, (a.track,)), speed=a.speed)
    if not opts.transpose and not opts.tracks:
        ap.error("choose what to make: --key or --semitones (transpose) and/or --track (practice tracks)")
    r = process(a.input, opts, text_bar, a.keep, audit=a.audit)
    if opts.transpose:
        print(f"{key_name(r.from_key)} -> {key_name(r.to_key)} ({r.semitones:+d} semitones)")
    base = a.output or a.input.with_name(f"{a.input.stem}_{r.semitones:+d}.pdf" if opts.transpose
                                         else f"{a.input.stem}.pdf")
    base.parent.mkdir(parents=True, exist_ok=True)
    if opts.transpose:
        base.write_bytes(r.pdf)
        base.with_suffix(".musicxml").write_bytes(r.musicxml)
        print(f"{base}  (+ {base.with_suffix('.musicxml').name}" + (f", {r.chords} chord symbols)" if r.chords else ")"))
    for mode, data in r.tracks.items():
        track = base.with_name(f"{base.stem}_{mode}{'' if a.speed == 100 else f'_{a.speed:g}pct'}.wav")
        track.write_bytes(data)
        print(track)
    if r.audit:
        page = base.with_name(f"{base.stem}_audit.html")
        page.write_text(r.audit, encoding="utf-8")
        print(page)
    if r.review:
        page = base.with_name(f"{base.stem}_review.html")
        page.write_text(r.review, encoding="utf-8")
        print(page)
    if r.flagged:
        print(f"Check bars {', '.join(map(str, r.flagged))} (printed in red): the reader was unsure of them.")
