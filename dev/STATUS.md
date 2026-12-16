# Reading accuracy: where things stand (2026-12-15)

Read this first in a new session. It covers what reads the music, what each layer
changed (measured), how to measure, the rules, and what is open. The design of the
detector is in `LEARNED-READER.md`.

`dev/report.html`: accuracy by set, causes of wrong bars, give-up reasons, issues; update it with every measured change.

## How a page is read

1. **Audiveris**, our fork (`/internal/forks/audiveris`, GitHub `Tennys0nmiles/musicPDF-omr`;
   the app ships release `mp5` in `vendor/audiveris`, the harness uses
   `/internal/sheets-test/harness/reader-mp7`). It finds staves, bars, clefs, keys,
   heads (by templates), stems, beams, and its classifier names the other blobs
   (dots, accidentals, rests, tuplet digits…). It then assembles chords, voices and timing.
   `omr.py` runs it and loads its `.omr` (heads with grades and boxes) into a `Book`.
2. **Repairs** (`fixup.fix`, in order): `signs.fix_clefless`, `signs.fix` (checks clefs,
   keys, times, accidentals, rests, dots against the signs printed on the page: the PDF's
   own music font for a born-digital PDF (`pdftext.py`), else the **detector**),
   `signs._fix_by_heads` (a line pitched under a clef that is not there),
   `rhythm.solve`, `columns.solve` (bars timed by where notes stand),
   **`rebar.solve`** (the re-reader), ties, flags.
3. **The detector** (`detector.py`, `detector.onnx`, trained by `dev/detector/`): 83
   symbol classes by SMuFL code + masks (staff lines, ledger lines, stems, beams, barlines,
   slurs). It only finds symbols; it does not assemble music.
4. **The re-reader** (`rebar.py`): builds a bar from the detector's symbols (heads, stems,
   beams, flags, dots, rests, triplet 3s): columns timed across the part's staves, voices
   chained per staff, pitches from each staff's own spacing. Where it reads a bar in doubt
   and differs from Audiveris, its reading replaces Audiveris's. `MUSICPDF_REBAR`:
   `doubt` (default since c972316), `all` (every bar it can read), `0` (off).
   It still takes the layout from Audiveris (staves, parts, clefs, key, time, lyrics) and
   gives up (`_no(reason)`) on: grace notes, clef changes inside a bar, two voices sharing
   one stem line, heads of two shapes on a stem, some odd layouts. About 4 bars in 10.
5. **Flags** (red bars in Review): low-grade heads, bars that do not add up, dropped
   heads, …, plus bars the re-reader read differently and bars with a staccato the
   detector does not see (`signs.made_up_marks`: Audiveris took the ink of something it
   misread for a dot, e.g. a triplet's 3 or a ledger line's end, so the bar is suspect).

## Results (bars right)

| Set | Audiveris alone | + repairs (re-reader off) | + re-reader on unsure bars | every bar |
|---|---|---|---|---|
| Real 1928 scans, 7 pages (smp) | 76 stock / 73 fork | 89/121 | **93** | 96 |
| Real phone photos, 7 pages (smp) | 54 / 53 | 70/121 | **74** | 73 |
| Simulated scans, OpenScore (devscan os) | 330/466 | 377 | **382** | 377 |
| Simulated scans, Mutopia (midi bars) | 225/545 | 338 | **344** | 344 |
| Born-digital os5 / ms / set3 / mut5 | 322 / – / – / 249 | 419 / 701 / 957 / 361 | same | – |

- On born-digital PDFs most of the gain is from reading the PDF's own drawn signs, not
  a cleaner picture (OpenScore: Audiveris 321 → 389 from the PDF signs alone).
- Where the re-reader and Audiveris both read a bar and disagree, the re-reader was right
  14 times in 15 (real pages). Where they agree the bar is right ~90% of the time; they
  share layout mistakes (both use Audiveris's clefs/parts), so agreement does not clear a flag.
- Flags: the old rule caught ~55% of wrong bars with ~55% false alarms. The current rule
  (old + bars read differently + made-up staccatos) catches 12/15 wrong bars on scans,
  18/22 on photos, at 20/25 false alarms (pages whose bar count matches the answer).
- Held-out (score only, older code; `/internal/sheets-test/kept/chain-results.txt`):
  os-scan 62.1% → 65.3% with the detector, mu-scan 43.7 → 50.6, mu-photo 45.8 → 52.5.

## Experiment in progress: the detector inside Audiveris

Fork branch `detected` (not merged; `Detected.java`, hooked in
`SymbolsBuilder.evaluateGlyph`). Given `MUSICPDF_DETECTED=<dir>` with `sheet-N.tsv`
(`x0 y0 x1 y1 code score` per line, the detector's signs in the sheet image's pixels):
where a blob is one of the detector's marks (dots, staccato, accents, tuplet 3/6,
accidentals, quarter–32nd rests) Audiveris gets the detector's reading at its score;
marks the detector did not see on that ink keep `MUSICPDF_UNSEEN` of their grade
(default 1/3; 0 drops them); a dot (`DOT_set`) with no detector dot under it likewise.
On Gallagher p1 (scan) the 5 made-up staccatos are gone and the triplet is read.
Measure: `dev/eval/omrdet.sh` (no detector / 1/3 / 0, real scans and photos).
If it wins: check the simulated scans, release the fork (mp8), and make `omr.run` write
the tsv files (the detector runs before Audiveris; reuse its `Found` in `signs`).
Next after that: Audiveris's heads, stems and beams from the detector (the owner wants
the whole symbol stage swapped, measured step by step).

Measured (`dev/eval/omrdet.sh`, real pages, re-reader on unsure bars): scans 93 → 93
(Gallagher bar 3's triplet fixed; bar 20 lost, as its made-up staccato no longer sent it
to the re-reader), photos 74 → 75. `MUSICPDF_UNSEEN` 1/3 and 0 gave the same.

## Note positions: the detector's heads measured locally (2026-12-15)

`dev/eval/heads.py` / `heads.sh`: where the re-reader's head (detector box) and
Audiveris's are a step apart, which the answer has. With one straight staff per line,
photos had 59 such heads, Audiveris right in 44, the detector in 2: the fault was the
straight staff, not the detector. `rebar._local_staff` (the five lines of the detector's
staff-line mask in the head's column) and `rebar._ledger_pos` (ledger lines counted in
the head's column; on the last one when it runs through the head's middle) leave 3, all
three the detector right; scans had none either way. Measured heads keep the detector's
place (`MUSICPDF_LOCAL_STAFF`, default on); the old rule (Audiveris's place when a step
apart) holds only where the lines cannot be measured.

## Known wrong bars worth knowing (real pages)

- Gallagher p1 (scan): bars 1–2 a grace note's sharp applied to the main note; bar 3 a
  sixteenth triplet read straight (the 3 taken for a staccato); bars 19, 20, 22 ledger
  notes a step off (a ledger line's end taken for a staccato); 13, 15 chord notes.
- 'Taint p4 (photo): an invented baritone clef on the right hand (now fixed by
  `_fix_by_heads` for bars 2, 3, 5); one line's staves given to the wrong parts.
- 'Taint p3 (photo) bar 12: a ledger note a step off when the re-reader distrusts
  Audiveris's position (detector positions drift on photos).
- Specks on scans are not more common near errors (0.3% of heads in wrong bars vs 1.0%
  in right ones): not a signal.

## Wrong bars by cause (`dev/eval/causes.py`, 2026-12-15, local staff on)

Scans 26 wrong: layout 10, notes missing 6, several 3, extra 2, grace 2, timing 2, step 1.
Photos 45 wrong: layout 23 (16 = Gallagher p3 photo, Audiveris crashed: a brace not found
beside its staves gave null bounds; fixed in the fork, `BraceInter.getBounds`, branches
`musicpdf` 4db514e and `detected` 8821122), notes missing 6, several 5, extra 3, step 3.
CAUTION: the answer key puts Gallagher p3's first bar at the end of p2 (p2: 18 bars in
the answer, 17 printed; p3: 16 vs 17), so the scan "layout" bars there are the key's
page split, not ours.
`MUSICPDF_LOCAL_STAFF` (rebar's local staff + ledger counting): ON since 2026-12-15 night.
It first hurt the simulated scans (devos all 377 → 351): blurred ledger lines counted as
several, and the staff's bottom line counted below it. Guards: pieces within half a space
are one line, counting starts half a space past the staff, only from the first ledger
place, and a count may move a note one step at most. Then: real scans 93 → 95 (all 98),
photos 75 → 77 (all 78), simulated and born-digital unchanged, nothing broken.

NEXT (found 21h40): photos' worst layout fault = a brace missed on one line: Audiveris
reads that line's staves as separate one-staff parts, so the whole page's parts misalign
(Gallagher p3 photo: line 4 staff_parts [(0,1),(1,1),(2,1)] vs lines 1-3 [(2,1),(3,1),(3,2)],
4 parts instead of 2; 'Taint p4 photo the same). Planned fix: map each line onto the page's
majority staff layout (same staff count) and merge the stray parts.

## Signs the detector reads right in wrong bars (2026-12-15 late, `dev/eval/symbols.py/.sh`, `symbols_sum.py`)

Half the wrong bars on real pages hold an accidental or dot read wrong (scans 16/27,
photos 22/42). The answer key marks accidentals not printed (carried in the bar), so
compare against print, not its counts. The detector seeing an accidental our reading
lacks: photos 12/42 wrong bars vs 3/78 right ones (a strong flag). Gallagher p3 photo,
printed bar 4: the detector reads all heads and sharps right; Audiveris drops the voice's
C#5, puts a D#4 at C4 and times the chords late, so the sharp cannot land. Not a training
problem. UNCOMMITTED in signs.py: `_printed_notes` names a printed head by the reader's head
on it (its place) and keeps an ("order", ...) list; `_fix_accidentals` falls back to the
k-th head of that line/space when the beat differs. Untested on the sets. NEXT: bars where
the detector sees sure accidentals/heads the score lacks go to the re-reader (doubt), and
where it gives up, patch notes from the detector's sure heads (add missing, move a step).

## Measuring

Data that must not be lost is in `/internal/sheets-test/kept/` (kept Audiveris readings
`ext-keep/fork-smp-{scan,photo}`, born-digital `bd-keep/`, argument lists and
`rescore.py` in `gen/`, onnxruntime in `ort/` for `PYTHONPATH`). Answers:
`/internal/sheets-test/external/smp/repo/scans/<page>/page.musicxml`.
Scripts in `dev/eval/` (outputs go under `$WORK`, default `/internal/sheets-test/work`):

- `snap.sh` (`source`, then `snap TAG`): a copy of the code to score, so edits during a
  run do not mix versions.
- `smp.sh TAG`: real scans and photos, re-reader off / doubt / all (`layers.py` rescoring
  kept readings, `xbars.py` bars, `ser.py` symbol error rate).
- `dev.sh TAG MODES…`: the simulated scans. `born-digital.sh TAG`: the four born-digital
  sets (Mutopia bars then by `harness/midibars.py`).
- `why.py KEEPDIR` (env BAR, PART): per bar, what the re-reader read or why it gave up.
- `judge.sh KEEPDIR TRUTH`: per bar where they differ, who was right (env CLASSIFY=1:
  every bar, agree/disagree/unread × flagged × right).
- `barsdiff.py READ ANSWER`: per wrong bar, the notes extra and missing.
- `omrdet.py`/`omrdet.sh`: rerun Audiveris with the detector given (see above).
- `review_one.py`: a Review page for one result.

## Rules

- `/internal/sheets-test/heldout` is for scoring only; never debug on it.
- 16 GB machine: one heavy job at a time, each under
  `systemd-run --user --scope -p MemoryMax=… -p MemorySwapMax=0`; check `free -m` first.
- Never restart the owner's running app; stop only your own processes, by PID
  (never `pkill -f`).
- Push `own-engines`, wait for CI on all three systems, then fast-forward `main`.
- Big effective changes over many narrow rules; check every wrong bar on a shown page,
  not only error tallies.

## 2026-12-15 night: the detector corrects Audiveris's notes (unsure-bars mode stays default)

| | Audiveris alone | morning | after |
|---|---|---|---|
| real scans | 73 | 89 | 99 / 121 |
| real photos | 53 | 67 | 79 / 121 |
| simulated OpenScore | 330 | 377 | 385 / 466 |
| simulated Mutopia | 225 | 338 | 346 / 545 |

Born-digital unchanged throughout (420/466, 701/727, 957/970, 361/545). In order:
- 702fbb3 accidentals land on the reader's note under the printed head; unread accidentals → doubt.
- 4a8222b local staff + ledger counting ON (guards for blur; see above).
- bcf44ad `_fix_steps_by_detector`: a note one step from the detector's (locally placed) head moves.
- cfa9678 `unread_heads`: a dropped chord note goes back on its chord's stem; other unread
  sure heads → doubt + flag. `dev/eval/missing.py` counts detector heads the reader lacks.

Why the re-reader gives up (real pages; scratch tool lay/giveups.py, rebar.WHY + a `_timed` hook):
two voices on one staff 8/19 scans, 9/20 photos (the top cause); heads of two shapes on a stem 4
(scans); timing other 4/3; stem not seen 2/2; small (grace) heads 1/3. A second voice's rest
printed beside the other voice's notes made a column of its own: `_timed` now also tries
joining a rest column to its neighbour (uncommitted until measured: rb13).
Next: heads of two shapes on one stem (split by stem end), then the fork release (mp8).
Also uncommitted in rebar.py (with the rest join): a stem carrying heads of two shapes that is
beamed or flagged takes them all as black (the detector misread one; Gallagher p1 bars 8, 17).
Real pages with the rest join (rb13): scans 99 -> 100, photos 79 -> 80; the simulated sets and
the beamed-stem rule (rb14, real pages) were still being measured: compare per bar to rb12, then
commit if nothing breaks, and update dev/report.html.

## 2026-12-16: born-digital Mutopia scoring fixed
- arioso.pdf page 3 is a separate cello part the MIDI does not play: the kept reading
  (bd-keep/mut5/arioso) has a `score-pages` file (2) and kept/gen/rescore.py cuts the result
  after the last bar on that page. (The simulated-scan Mutopia set, devscan, still has it.)
- midibars.py (harness; backup midibars.py.bak-1215) gave every bar the meter's length, so a
  bar printed short at a repeat or ending (arioso bars 7-9: half bars) shifted the rest of the
  piece against the MIDI. Now such a bar is as long as its notes. Committed code re-scored:
  Mutopia born-digital 362/521 (arioso 4/24).
- fixup._mark_short_bars: the repairs padded those bars to the meter too. A bar most voices
  read short, a whole number of beats, beside a repeat sign or under an ending keeps its length
  (attribute mp-short while repairing). Arioso 4 -> 11/24, Mutopia 362 -> 369/521; full check rb15.

## 2026-12-16 (later): the print as the answer on born-digital pages
Validated in full check rb19 (nothing broke on any set; real 100/80, devos 386, devmu 378/545,
os5 421, ms 701, set3 957, Mutopia 373 -> 376/521):
- omr: a bar split by a mid-bar repeat (FIRST_HALF/SECOND_HALF stacks share an id) exports as
  two bars; the page geometry now numbers them two, so later bars on that page are no longer one
  off (every repair hit the wrong bar there: menuet 29/30). Heads carry the reader's own time
  (`Head.time`, from the .omr voices' slots); a mid-bar clef takes effect from its first note's
  time (`_clef_when`, pilm bar 14), not from where the note is pushed right of it.
- signs: a sign belongs to a system within 6 spaces of its nearest staff, by that staff's own
  spacing (arioso's small cello staff above the piano; Chopin's low octaves); a notehead inside a
  line of words (metronome mark) is not a note; staff positions by each staff's own spacing.
- signs.unprinted_pitches: every printed head of a bar (timed or not, unison drawn twice counted
  once) against the bar's notes, per part; a difference flags the bar (certain): 43 Mutopia bars
  fire, 41 really wrong. 8va/8vb lines undone and small (cue/grace) heads left out (Feeling Good
  bars 85-110 fired on its 8va: fixed after rb19, check rb20).
- signs.unread_heads on PDF pages without the detector: a printed head with no reader note goes
  into the chord on its stem at its exact place, with its own accidental.
- fixup: `_misfilled` flags a bar only when a voice runs past it or none fills it (Mutopia flags
  43% -> 62% real; real scans recall 67 -> 57%: to look at); six-to-a-beat groups (rest + 5 beamed)
  read as 6:4 (Tschaikowsky 31, 33); `_clef_when`.
- harness midibars: re-syncs on any MIDI note start within a bar after a mismatch (swallows as a
  scan: one dot short in its pickup made all 25 bars wrong; 0 -> 22). devmu 356 -> 378.
Measured, not default: MUSICPDF_BD_DETECT=1 runs the detector on born-digital pages too (PDF
signs exact + the detector's strokes) so doubt bars get re-read as on scans: rb17x +24/-14 bars.
The breaks were the re-reader losing triplets: a PDF sets the 3 in italic text, now given to it
(`_tuplet_threes`), and a 3 is taken up to 6 spaces off the staff (menuet bar 12). Check rb20x.
Same PDFs as printed-and-scanned pages (devmu) now beat the PDF-symbol route, 378 vs 373 of 521
bars: the scan rules fix 17 bars the PDF route does not.
Next: read stems/beams/ties/slurs from the PDF's drawn shapes (exact rhythm and tie vs slur on
born-digital pages); January's sextuplet voices; the real-scan flag recall.

## 2026-12-16 (night): rhythm marks are the bottleneck
What is read as what, 145 wrong born-digital Mutopia bars (scratch lay/kinds.py, MIDI lengths):
61% right pitches with a length misread (tuplets missed 32, beam count off 32, slur read as tie,
dots), 26% notes missing/extra (a third tie side effects), 8% assembly (right lengths, wrong
times), 3% pitch, 3% MIDI ornaments. Same mix on the scanned copies (devmu). Pitches are not the
problem; Audiveris's beams, ties and tuplets are, and the PDF draws all three exactly.
- pdfshapes.py (new): a born-digital page's drawn stems, beams, ledger/staff lines, barlines,
  curves; tie_or_slur by the curve's ends and bulge. pdfshapes.fix_ties after _slurs_to_ties
  (MUSICPDF_PDF_TIES=0 off), LilyPond PDFs only (MuseScore ties bulge like slurs: retune against
  OpenScore truth first). Mutopia 381 -> 397/521, none broken (Tschaikowsky's 8 "missing note"
  bars were its slurs read as ties).
- fixup: unmarked six-to-a-beat figures and bars of them re-timed (_sextuplet_figures,
  _unmarked_sextuplets, _sextuplet_bar): Tschaikowsky 66 -> 71; rb21d: os5/ms/set3 unchanged
  bar for bar, real pages unchanged.
- dev/eval/review_wrong.py: red = a pitch the bar does not hold at all; doubled voices no
  longer red; same re-sync as the scorer (arioso's red marks were nearly all right notes).
Next, in order: PDF beam counts -> note values (102 stems differ, 25 wrong bars); the PDF's italic
3s in fixup (not only the re-reader); ties for MuseScore PDFs; the same marks from the detector
on scans. Full check rb21 (scan sets, BD_DETECT) was still running at this commit.
