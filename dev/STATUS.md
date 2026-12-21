# Reading accuracy: where things stand (2026-12-17)

Read this first in a new session. It covers what reads the music, what each layer
changed (measured), how to measure, the rules, and what is open. The design of the
detector is in `LEARNED-READER.md`.

`dev/report.html`: accuracy by set, causes of wrong bars, give-up reasons, issues; update it with every measured change.

## How a page is read

1. **Audiveris**, our fork (`/internal/forks/audiveris`, GitHub `Tennys0nmiles/musicPDF-omr`;
   the app ships release `mp10` in `vendor/audiveris`, the harness uses
   `/internal/sheets-test/harness/reader-mp10`). It finds staves, bars, clefs, keys,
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
   `all` (default since 2026-12-18, the owner's call: every bar it can read; bars not in
   doubt only as printed, no misreading supposed), `doubt` (only bars in doubt; the default
   from c972316 to then), `0` (off).
   It still takes the layout from Audiveris (staves, parts, clefs, key, time, lyrics) and
   gives up (`_no(reason)`, every give-up now names one) on: grace notes, a head whose stem
   it cannot see, bars that do not add up, heads of two shapes on a stem, some odd layouts.
   It reads a clef change inside a bar (the score must have it too), a piano bar one hand at
   a time when both together fail, unmarked triplets, and a head two voices share.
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
| Born-digital os5 / ms / set3 / mut5 | 322 / – / – / 249 | 419 / 701 / 957 / 361 | – | **437 / 710 / 969 / 425** (PDF read itself, item 20) |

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
- `flags.sh TAG`, `compare.py RUN_A RUN_B -v`: all ten sets from a snapshot, bars and flags, then
  before against after. The sets are in `/internal/sheets-test/kept/sets/` (they were only in /tmp).

## Rules

- `/internal/sheets-test/heldout` is for scoring only; never debug on it.
- 16 GB machine: one heavy job at a time, each under
  `systemd-run --user --scope -p MemoryMax=… -p MemorySwapMax=0`; check `free -m` first.
- Never restart the owner's running app; stop only your own processes, by PID
  (never `pkill -f`).
- Push `own-engines`, wait for CI on all three systems, then fast-forward `main`.
- Big effective changes over many narrow rules; check every wrong bar on a shown page,
  not only error tallies.

## How to work (lessons so far)

- Find the cause on the page first: put each original line above its reading and look.
  Tallies hide causes, and a 200 dpi render can invent errors (look at 400 dpi).
- Fix where the error is born (the image, the reader's input) when you can. When you
  cannot, one general repair at the end beats a rule for each case.
- Before shipping, count how many kept test pages the change touches. A handful means
  look at each one; many means it is not the narrow fix you think it is.
- Score with the report's own scorer (`xbars.py`), never `audit.check`: it is far stricter
  (903 wrong bars against 296 on the same photos) and misleads any rate built on it.
- Rescore kept readings (no Audiveris) on all ten sets, before against after, each from
  a snapshot. Ship only if no set loses.
- A fix tuned on one piece is unproven until the ten sets have run: a batch that took a song
  from 36 to 51 bars of 51 lost 14 bars elsewhere (2026-12-17). Then run each switch alone on
  the pages touched, and look at the lost bars on the page.
- Put every behavior change behind an env switch (`MUSICPDF_X=0` turns it off), so
  before and after is one variable.
- Flags: judge precision and recall together. The owner reads a false flag as noise.
  A flag reason must be right well over a third of the time to stay red.
- The owner's own uploads are the best test cases. Their saved copy may come from an
  older reader, so re-read it with current code before judging, and never compare bar
  by bar when the bar counts differ. Their songs are copyrighted: never in the repo.
- Famous pieces have answer keys you can find (Mutopia, OpenScore, IMSLP); a key turns
  "looks wrong" into a number.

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

## 2026-12-16 (day): what the real sets still get wrong, and the fixes for it

Wrong bars by kind (`$S/tools/xkinds2.py`), after the morning's commits:

| | real scans (16 wrong) | real photos (22) | iPhone photos (487) | old prints (423) |
|---|---|---|---|---|
| notes missing | 3 | 3 | 12 (+111 missing and extra) | 163 (+107) |
| notes extra | 8 | 9 | 46 | 27 |
| accidental / step | 2 | 2 | 98 + 6 | 28 + 8 |
| rhythm | 2 | 6 | 8 | 23 |
| bar not read (no partner) | 1 | 1 | 183 | 16 |

1. **A photo line whose clef the detector missed switched off every sign check on the page.**
   `signs._printed` gave up (None) when any line lacked a clef at its head: on 22 of 81 iPhone
   photos (all curled or slanted), so their keys, times, accidentals and clefs went unchecked
   (the wrong accidentals were nearly all lost key sharps: F#->F, C#->C). Now, on detector
   pages only, such a line takes the clef printed on the staff's nearest line (each line
   repeats the clef in force), and the key in force carries on where no key sign was seen there
   either (an unseen key read as "no sharps" put a line in C). The clef's line and the key
   signs' places are measured against the staff as the detector's staff lines run there
   (`rebar._local_staff`; a curled line's head sat off the straight staff: alto read as tenor).
   iPhone photos (same readings) 2121 -> 2268/2681; viola photos 85 -> 133/184. Born-digital
   pages keep the strict rule; every other set unchanged. (9ece3ee)
2. **Old prints with no time signature on the page** (4 of 19, 2/112 bars right): the reader's
   bar lengths scatter too widely to infer one, and without a meter the re-reader skipped every
   bar. `fixup._detected_meter`: the length most bars the detector can read fill exactly
   (`rebar.bar_fits`, a second dot dropped where needed), ties to the length more of the
   reader's bars come to; at least 4 bars. Polish 125 -> 129/565 (page 002: bar 2 read exactly). (4f56ae9)
   The zero pages fail deeper: Audiveris loses notes (whole bass chords) and the detector times
   only a few bars per page (dots of stepped chord heads read as a double dot, etc.).
3. **Image changes for photos and faint prints** (`omr._pale_strokes`, `photos.straighten`):
   stems repaired on every picture; staff lines only where under 75% of staff lines are whole
   (`omr._whole_lines`: simulated scans 0.92-1.00, bad old prints 0.05-0.50); a curl followed
   only where it leaves the straight fit by over 1/8 staff height; rows stretched to even staves
   only where staff height grows by 1.35 or more down the page (angled photos 1.52-1.71, others
   <= 1.23). Old prints (fresh reads, mp8): 63 -> 125/565 (notes read 64 -> 81%); simulated
   scans 386 -> 383 OpenScore (the reader crashed on a different page in each run; +2 on the
   pages both read), 381 -> 385 Mutopia.
   The curl gate cost camera photos: on 31 curled iPhone photos (1026 bars) gated 728, staff
   lines always 731, curl always followed 802. So a camera photo (`photos.load`, which knows
   it is one) always follows its staves (`straighten(photo=True)`); a picture inside a PDF keeps
   the gate. iPhone photos read fresh with all of it (mp9): 2268 -> 2303/2681 (angled 238 ->
   275/331; curled, curled in shadow, flat, shadow and stand within 2 bars of before).
4. **One failing page lost the whole score** (Fauré's 4th page: a chain of null staves after its
   lower staves came out as one-staff systems). Fork `musicpdf`: null-staff guards in
   `ArcRetriever`/`SlursBuilder`; a sheet whose processing fails is flagged invalid and the
   rest exported (`Book.transcribe`); a sheet left out no longer splits the book into
   movements (`Book.createScores`), which the app refuses. Released as mp9 (Windows, Linux,
   Apple Silicon; Intel Macs keep mp7): Fauré 0 -> 28/48. (6e06190)
5. Checked and set aside: two voices sharing one notehead (6 old-print bars wrong by that alone).
   Candidate, not tried: Audiveris's small-heads switch is off (`ProcessingSwitches.smallHeads`,
   its CUE_BEAMS step skipped), so grace notes on scans and photos are read as ordinary notes
   (piece i's grace groups as sixteenths on every photo; "grace notes differ" 8 photo bars, 18
   old-print bars). Needs fresh reads of every set, born-digital included, to adopt. The owner
   chose to leave grace notes for checking by hand (dev/report.html, 12-15): ask first.
6. The engraver's alto/tenor clef redrawn as engraved ones are (8278036).
7. **The re-reader on old prints: stems and beams.** Of 530 doubtful old-print bars it read
   72; the rest it refused: 135 "stem not seen" (the stem mask breaks where a chord's heads
   sit on the stem, and every piece fell under the 1.5-space minimum), 157 "does not add up".
   The second was mostly beams: inside a beam group a stem's mask stops at the first beam, so
   counting beams inward from the stem's end missed the second (16ths read as 8ths). Now
   (`rebar.py`): pieces of a stem in one column joined across head-sized gaps (`_joined`);
   a stem may stop a space short of its head's middle (`REACH`); beams counted from a space
   past the stem's end (`BEAM_PAST`); a chord's dots, one per head in one column, count once
   (they were a double dot, rescued only by `_drop_a_dot`). Bars read 72 -> 146; old prints
   129 -> 168/565 (Mutopia scans 384 -> 386, OpenScore scans 387 -> 388, all others the same).
   What it still refuses: stems the mask barely has (~110 heads), grace notes (41 bars),
   clef changes (28), and timing (124: old-style quarter rests missed, cross-staff beams 15,
   one-note fixes unique in only 19).
8. **A crash lost a whole page**: a bar re-read under an 8va line with a rest in it
   (`_octave_lines` read a rest's notes). Fixed; and a fault inside the re-reader now skips
   the re-reading instead of the score (CI runs with `MUSICPDF_STRICT=1`, which re-raises).
9. **Multi-bar rests on photos** (parts: an H-bar with "2" or "4" above, read as one bar or,
   at a line's end, as none): the count now also comes from the detector's digits, and a
   count past a line's last bar over an H-bar (`_h_bar`: a band of ink on the middle line,
   the detector seldom names one) adds its bars after that line. iPhone photos 2303 ->
   2401/2681 (31 pages gain, none lose; pieces j, r, p, q, l, k).
   Candidate, not done: a barline the reader missed (bars run together: 12 photo pairs, 1 on
   old prints); the detector's barline mask could split the bar where the reading fills two.
10. **Photo "accidental" errors were mostly keys missed on curled lines** (64 bars, 50 on
   curled photos): a page whose curled first lines showed no clef read their key under no clef
   (o2: three flats, read with none); now `_printed` runs again seeded with each staff's first
   clef shown (`SEED_CLEFS`). And a line-head key whose signs a curl moved off their lines
   (l2: B E A read C E A; r2: one of two sharps seen) keeps the key in force when its signs
   are all of that key's kind and no more of them (`KEEP_BENT_KEYS`; a change reads in
   order). iPhone photos 2401 -> 2413 -> 2421/2681; every other set the same.
11. **A photo's far line out of focus lost its staff.** Taken at an angle, the far end of the
   page is soft: its staff lines a pale gray the cut to black and white lost, and with them
   the reader's line (r2-angle bars 1-8, l2-angle 1-5, m2-angle 1-4: the first line, every
   bar). Staff lines were mended only on a page whose lines broke nearly everywhere (old
   prints); now also on the staves of any picture whose own lines broke (two of five or
   more: `_whole_lines(regions=True)`, `MUSICPDF_LOCAL_LINES`). The six worst pages 163 ->
   179/213; all 81 iPhone photos (fresh) 2421 -> 2437/2681; old prints 168 either way; the
   simulated OpenScore scans' black-and-white images identical.
   **The reader is not repeatable:** the same image read twice gave one page 29 and 18 of
   31 bars (Mendelssohn, simulated scan). Judge a change by its totals over many pages, not
   by one page's swing.
12. **Curled staves followed to their ends.** Straightening follows each staff from its middle
   out, looking for its five lines with clear paper between; it stopped at three misses in a
   row, which rests, beamed notes and the clef made (curled iPhone photos: 54 staves covered
   35-89% of their length, their ends left bent, the reader losing the last bars of a line).
   Now it steps past five misses and allows one filled space (a notehead), and it follows the
   gap between lines as it does the slope: where a page curls away its staff is seen
   foreshortened, the lines closer (n2-curve-shadow: one line lost step by step). Every
   staff of six curled test photos now followed end to end. Fresh iPhone read: 2437 ->
   2493/2681 (with the fork's mp10, below). A point-by-point fit where a smooth curve missed
   a staff by a quarter space (fired on 32 of 81 photos) was taken out again: without it
   2503, within the reader's noise, so not worth the rule.
   **Fork mp10:** removing a dot could remove another edge of the same inter while Audiveris
   looped over its edges ("no such edge in graph: Exclusion"); the whole sheet was lost
   (i2-curve-02: 0 -> 22/33 bars). Edges are now removed one at a time, each only if there.
13. **Flags measured on every set** (`dev/report.html`, "How well the red flags work"; flagged
   bar numbers from the reading log, 1-based, against the scorer's wrong bars; pages read not at
   all left out). All sets: 758 of 989 wrong bars flagged (77%); 46% of flags right; 15% of
   right bars flagged. Old prints 91% caught (but 67% of their right bars flagged too); iPhone
   photos 56% caught. Every photo rhythm error is flagged; the silent ones are what the page
   cannot disprove (iPhone, 68 classed: 24 not read, 17 accidentals, 8 grace, 7 missing).
14. **App: pages built up a photo at a time.** A phone's camera gives one photo per pick and
   each pick replaced the last; now picks add numbered page tiles (move, remove); a scan with
   camera names is named by its date. (A Scan pages button that opened the camera directly was
   taken out again: the phone's own menu has Take Photo, which adds a page the same way.)
15. **The owner's phone photos of a song (voice and piano, 4 pages, 51 bars)** came out with
   its first two lines split: the thin line down the system's left edge, all that joins the
   voice's staff to the piano's, was a faint broken gray, so the reader took the voice's staff
   for a system of its own (voice bars played, then the piano's; 10 bars became 15). The voice
   then had no key in its first bars, the source key was taken as C (it is D-flat), and the
   song asked for in A came out in B-flat; the practice track would not play on the iPhone.
   Fixes: `omr._connectors` mends that line (pictures only; between two staves whose left ends
   line up, where a thin gray ridge runs down most of the gap; snapped to the line the cut kept,
   filled down both staves; 1 of 114 kept test pages changes, an old print's piano brace line);
   `fixup._join_split_parts` gives a line whose staves became one-staff parts of their own back
   to the usual parts (same staff count, same clefs; the strays dropped); `engrave.start_key`
   votes the parts' keys at their own first notes (a tie to the part sounding first; on 4,016
   scores it changed 14, all for the better but a no-notes sample, which keeps the first
   signature); the app serves tracks and PDFs in byte ranges. Read again (from the saved
   half-size pages): 15 lines of 3 staves, 51 bars, D-flat -> A, **35/51 bars right by eye
   (voice 50/51)**; the wrong ones are piano chords lost or turned to rests (26, 29, 30, 34,
   38, 48), left-hand rhythms (8, 14, 28, 33), right-hand dyads (1, 2, 4), one dotted half (16)
   and a natural and a triplet the print lacks (36, 37). Flags: all 16 wrong bars flagged, but
   so are 30 right ones: three voices to a staff, the reader's rhythms rarely fill, and bars
   re-timed by columns (27) or re-read (33) stay flagged.

16. **The re-reader on piano and voice, and stale flags** (2026-12-17). Two of the owner's songs,
   keyed by hand (outside the repo: `kept/songs/*_key.py`; sets `song` and `shen` in
   `kept/sets/`). First batch tuned on the first song (36 -> 51/51) and then run on the ten
   sets: **14 bars lost there**. Each switch alone on the pages touched showed which ones;
   on the second song, not tuned on, that batch was worth 1 bar. What stayed, each behind a
   switch (all on):
   - `rebar.py`: one stroke that is two voices' stems end to end (`TWO_WAY`); a chord's place
     from the heads on its stem's own side (`OWN_SIDE`); a chord pushed aside by the other
     voice's note starts with it (`PUSHED`: stems apart, and closer than its neighbours stand);
     notes under one beam never start together (`BEAM_APART`); a ledger line hidden by its own
     head, from the trace it leaves in the mask (`HIDDEN_LEDGER`; measured from the staff
     instead, it lost 12 bars: old prints space ledger lines wider); a faint stem in pieces
     (`FAINT_STEMS`) and, when a bar cannot be read, up to three heads scoring 0.35-0.5
     (`FAINT_HEADS`), both only on a staff or where ledger lines lead to it (a letter of the
     words became a D7); a hollow head has no flags (`HOLLOW`); a note tied over the barline
     keeps its accidental (`TIED_OVER`); a whole-bar rest counts from the bar's start, not from
     the middle where it is printed (`BAR_REST`); a line crossing to the other hand's staff
     (`HANDOVER`, `EMPTY_STAFF`); a half note filled with ink, when one quarter made a half is
     all the bar needs (`FILLED_HALF`).
   - `signs.py`: a missed rest goes in by its place on the page, not by the reader's time, which
     is off for want of it (`REST_PLACE`); a note moved a step takes its head along, or the next
     repair finds nothing printed there and drops it (`MOVE_HEAD`).
   - `fixup.py`: eighths in a row are not all dotted to fill a bar, but in 6/8 and 9/8, where
     they are (`DOTS_APART`); a pickup all voices agree on is left short (`PICKUP`); a first bar
     numbered 0 that came out full is bar 1 (`FULL_FIRST`: the bar numbers stood one behind
     the print's).
   - Dropped: joining split parts before timing (1 bar won on the tuned song, 1 lost on old
     prints: a hand that can be read is lost with the one that cannot).
   - **Bars right, before -> after** (kept readings): old prints 168 -> 185, simulated scans
     388 -> 390 and 386 -> 390, real scans 107 -> 108, born-digital os5 420 -> 421, mut5
     398 -> 399; photos, iPhone photos, ms, set3 unchanged; no set lower. The songs: 36 -> 50 of
     51 (tuned on) and 30 -> 36 of 41. The second was 33 -> 34 by a looser count with the first
     batch, before it was worked on too, so neither is an independent measure any more.
   - **Flags**: what was in doubt about the reader's version of a bar (heads and accidentals
     unread, notes untimed, a rhythm guessed) no longer flags it once it is read again, on
     scores where less than a third of the bars are in doubt otherwise (`SETTLED`): "heads
     unread" was right 5 times in 46 there, 54 in 114 on old prints, where it stays. A staff
     with neither note nor rest no longer flags (`FLAG_EMPTY=1` brings it back). All sets: 671 of
     963 wrong bars caught (70%, as before), false alarms 740 -> 672, half the flags right. 82
     wrong bars were never read, so cannot be flagged: of those read, 76% are caught.
   - Left: a hand that can be read beside one that cannot (pol010 bar 13, shen bar 7: done in
     item 17, `HAND_ALONE`); "8vb" under one chord, with no dashed line (the detector has no such class).
   - Tools: `flags.sh TAG` runs every set from a snapshot and prints the flag tables (`flags.py`:
     bars by `xbars.py`, reasons recorded as the repairs run); `compare.py RUN_A RUN_B -v` the
     bars won and lost between two such runs. About 25 minutes a run, two sets at a time.
17. **Old prints: triplets nobody marked, heads two voices share, one hand at a time**
   (2026-12-17 evening). The old prints were the largest error source (371 of 963 wrong bars).
   Two pages read no bar right. Four re-reader changes in `rebar.py`, each behind a switch (all on):
   - `UNMARKED_THREES`: a run of eighths (or sixteenths, rests among them) whose count is a
     multiple of three, cut into threes from its start, is made triplets when the bar does not
     add up as printed, as long as no beam joins two of the threes. The meter test on a page
     with no time signature (`bar_fits`) tries it too, for bars no length fits as printed.
     pol001 (12 triplet eighths a bar over 4 quarters, no 3 printed, no time signature) 0 -> 10/20.
     A bar read this way is a guess, so it stays flagged (`GUESSED`).
   - `SHARED_HEAD`: a single head with a stem up from its right edge and one down from its
     left, both ending at it, goes on both stems: a melody quarter and the first note of the
     eighths under it. Its dot goes to the longer note only. pol003 0 -> 11/22.
   - `HAND_ALONE`: a piano bar that cannot be read whole has each hand read alone. A hand
     that reads goes in and the other hand's notes stay as read. Bars where a voice crosses
     between the hands are skipped. Such bars stay flagged (`book.partly`).
   - `CLEF_CHANGES`: a clef change inside the bar is read (the score must have the same
     change; a C clef is still refused). It was 37 give-ups on old prints.
   - Every give-up now names a reason (`_no`). `signs._drop_chord_notes` no longer crashes
     when two chords share a head.
   - **Bars right** (kept readings, `compare.py h6 ha7`): old prints 185 -> 229 (45 won, 1
     lost), simulated Mutopia 390 -> 396 (7 won, 1 lost), simulated OpenScore 390 -> 394, real
     photos 99 -> 100, the owner's second song 36 -> 37 of 41. Real scans, iPhone photos,
     born-digital sets and the first song unchanged (real scans: one won, one lost); no set
     lower. One hand plus clef changes alone came to 196 on old prints; triplets and shared
     heads the other 33. Flags: 627 of 908 wrong bars caught (69%; of those read 76%, as
     before), 1347 flags, 48% right. Leaving bars with a guess unflagged lost five caught bars
     (three iPhone pages' bar 2, Gallagher p1 bar 17), hence `GUESSED` and `book.partly`.
   - What the re-reader still gives up on, on old prints (part-bars): does not add up ~124,
     stem not seen ~90, small heads (graces) ~47. The 200 bars `why.py` shows as "?" are not
     give-ups: they are parts with no staff in that system (Audiveris split a piano page into
     three parts: pol002, pol004, pol005, pol015).
   - **Measured but not shipped:**
     - *The detector's stems drawn into the cut.* Audiveris drops heads it finds no stem
       for, and old prints' stems are 1-2 px of pale gray. On pol018 it found 561 head
       candidates and 195 stems, and kept 185 of the 346 printed heads. Drawing the detector's stem
       mask into the black-and-white image: old prints 185 -> 199 on the earlier repairs, but
       it cost a clean photo a bar (a stem's end joined to a rest) and simulated scans one.
       Drawn only where the cut has broken a stem, it is +4 on old prints over this item's
       repairs (229 -> 233) and changes nothing else, at ~0.5 s a page: too little to ship.
       Even with the stems drawn, heads merged into staff lines stay dropped (6 of 86 got a stem).
     - *Ties and slurs cut at barlines.* On iPhone photos Audiveris drops a barline that a tie
       crosses at the staff's edge, or a slur starts against: two bars become one and the
       line's bars after it shift (r2 bars 17-19 on five photos, i2 bar 30 on three). Clearing
       the detector's slur/tie-mask ink within 0.4 space of each detector barline, off the
       staff lines: **+18 bars on the 12 photos where it happens, none lost**, cost negligible.
       Not yet run on all sets (fresh reads, about 3 hours). The cause is in Audiveris's
       `StaffProjector` (the chunk beside a peak lowers its grade; `relaxChunk` already
       relaxes it when rescuing a barline). Relaxing it for a thin chunk in the fork is the other way to fix it.
       **The best next step for photos.**
     - Multi-bar rests on photos (q2 bars 1-2, j2 35-36, o2): `_multi_rests` handles all three
       layouts; these misses come from the count or the H-bar's own barline being missed.
   - Tools (in the session scratch, not the repo): fresh reads of kept page images with a
     changed cut, scored per page; `why.py` now takes `REPO` to run a snapshot.
18. **The re-reader: one search for what was misread, and notes kept to their own system**
   (2026-12-18). Steps 1 and 2 of the plan for our own reader (`dev/LEARNED-READER.md`,
   Stage 3). All in `rebar.py`, each behind a switch (all on):
   - `SEARCH`: a bar that does not add up is read as its likeliest misreading. Each
     correction has a cost (`_corrections`): a dot the detector half saw, a second dot, a
     half note filled in, a black head read hollow (its beams kept), a beam not seen, runs
     of unmarked triplets, a bar of triplets. Those the page shows are tried first, then a
     faint head, and only then guesses. Single corrections first, then pairs of corrections
     the page shows. The cheapest that makes the bar add up is taken; two as cheap that read
     the bar differently leave it as Audiveris had it. This replaces the fixed chain
     (`_drop_a_dot`, `_fill_a_half`, `_beamed_threes`). Costs come from how often a bar read
     with each correction was right (calibration table in `LEARNED-READER.md`). Dropped:
     a beam made up (right in 1 of 13 bars), a dot no one saw (lost the owner's
     Shenandoah bar 18), and pairs with a guess in them (1 in 7).
   - `NEAREST_LINE`: a sign goes to the nearest staff on the page, unless ledger lines
     lead from it to a staff of this system. Half the heads with no stem on old prints were the
     next system's notes.
   - `LEDGER_STEMS`: a note on ledger lines, whose stem the mask sees only inside the
     staff, gets that stem.
   - `DOT_PAST_FLAG`: an eighth's dot is measured from its flag (Minuit, chrétiens bar 4).
   - **Bars right** (`compare.py ha7 s4z-doubt`, today's default mode): old prints 229 -> 245
     (21 won, 3 lost), simulated Mutopia 396 -> 400, real photos 100 -> 104, real scans 108 -> 109,
     iPhone photos 1252 -> 1254 and 1251 -> 1254. OpenScore and both of the owner's songs
     unchanged; born-digital sets unchanged (the re-reader does not run there yet). Cost: about
     0.15 s a page more in every-bar mode, nothing measurable in the default.
19. **Every bar re-read by default; ready for born-digital pages** (2026-12-18, later).
   - **`MUSICPDF_REBAR=all` is the default now** (the owner's call). Bars Audiveris had no
     doubt about are read only as printed (`rebar.solve(plain=...)`): no misreading
     supposed, no faint heads, no hand read alone. There, a supposed misreading had been
     right in none of 5 bars, and plain readings won 38 and lost 17. Cost: 0.05-0.09 s of
     CPU a page (pol013, an iPhone page, a real scan), out of 21-27 s of repairs.
     `dev/eval/flags.sh` measures the default now.
   - For the born-digital session's PDF reader (`pdfread.found`, which sets `found.exact`):
     on an exact page, only what a printer leaves out is supposed (unmarked triplets, and
     only where each three share a beam; which voice a dot belongs to), and no faint
     heads. Bars read from such a page settle the reasons built on Audiveris's heads
     (`book.exact_read`). Two stem pieces in line with an empty gap of over half a space
     between them stay apart there (one voice's chord over another's note). Not on scans:
     pale stems lose pieces of mask, and it cost 2 bars.
   - A head two voices share gives its dot to the longer note, unless the bar adds up only
     with it on the shorter one (`SHORTER_DOT`). On an exact page, a dot column set past a
     neighbouring chord can be the note's own (`DOT_PAST_CHORD`).
   - Audiveris's staff for a head is checked against nearer systems too (`KNOWN_NEAREST`:
     +18 bars read on 3 iPhone pages, which Audiveris had right already). A dot beside a
     head far out on ledger lines is the head's (`FAR_DOTS`). A rest between two staves of
     a line goes to the nearer, up to 4 spaces out (`BETWEEN_RESTS`).
   - A key signature whose accidentals do not start at the clef's end leaves the bar unread
     (it used to crash there; read anyway, the key's accidentals became the notes').
   - **Bars right**, against item 18 in its default mode (`compare.py s4z-doubt s9-all`):
     old prints 245 -> 253, iPhone photos 1254 -> 1270 and 1254 -> 1269, simulated OpenScore
     394 -> 396, simulated Mutopia 400 -> 401, real photos 104 -> 105; real scans and both of
     the owner's songs unchanged. No set lower, in either mode.
   - Our own reader, step 4 (`dev/LEARNED-READER.md`, Stage 3): a frame from the detector's
     masks alone (`dev/own/maskframe.py`) matches Audiveris's on all 14 real scan and photo
     pages, and on old prints is right where Audiveris's frame breaks. A page read with no
     Audiveris at all (`dev/own/ownpage.py`) gets pol015 16 of 28 bars right, against 6.
20. **Born-digital pages read from the PDF itself** (2026-12-18, night; the born-digital session).
   - `pdfread.found(book, i)` gives the re-reader a born-digital page the way the detector
     gives a scan, but exact: the music font's signs as set (score 1.0), and the masks
     (stems, beams, staff and ledger lines, barlines, ties and slurs) drawn from the PDF's
     vector paths (`pdfshapes.read`) on the detector's grid, each stroke as printed.
     `found.exact = True`. Hooked into `signs._music` (`MUSICPDF_PDF_FOUND`, on). No detector
     runs on such a page; its signs and strokes are what the detector was trained to
     imitate (its training labels came from `pdftext` and `pdfshapes`).
   - A page is born-digital when its pictures cover at most half of it and its text layer
     holds characters of a SMuFL music font (or LilyPond's Emmentaler, by glyph name):
     page by page. A flattened PDF, or one set in a pre-SMuFL font (Opus, old Maestro),
     takes the picture route.
   - Fixes it needed, each a switch (all on): `MUSICPDF_FLAT_BEAMS` (a level beam is a box:
     it went to "other", beamed eighths became quarters); `MUSICPDF_STEM_HEADS` (a stem a
     staff high with a head at an end is no barline: 453 of 8272 "barlines");
     `MUSICPDF_PDF_WHOLE_BEAMS` (`fix_beams` changes a beam group whole or not at all:
     Strauss bar 30 was half converted); `MUSICPDF_LILY_FLAGS` (LilyPond's flags were never
     read: ~570 in 9 of 12 Mutopia PDFs, each flagged eighth a quarter);
     `MUSICPDF_LILY_SCRIPTS` and `MUSICPDF_PDF_DETECTOR_CODES` (LilyPond's articulations
     read; signs handed over in the detector's codes, a staccato below as above: without
     them `made_up_marks` put 377 born-digital bars in doubt, with them 85).
   - Tried and dropped: one stroke for a stem's two pieces in line across two staves. The
     gap is printed; they are two voices' notes.
   - **Bars right**, every-bar mode, 4a084db alone -> with this (`compare.py pf2b pf2`):
     OpenScore 421 -> 436, MuseScore set 702 -> 710, set 3 958 -> 969, Mutopia 399 -> 425
     (+60; won 63, lost 3); with c7d770e OpenScore 437. Flags on these four: wrong bars
     204 -> 144, wrong bars unflagged 44 -> 37, right bars flagged 207 -> 202. The scan,
     photo and old-print sets cannot change: none of their 142 PDFs has a music sign.
   - Still unread on exact pages: chords whose heads span two staves on one stem (Fauré:
     36 of ~96 bars "does not add up"); voices written wrong from right events (pilm bar 4).
21. **Fewer false flags on bars the re-reader read; a double flat by its bowl** (2026-12-18,
   night; the owner chose option C of three).
   - On a bar the re-reader read (the same or differently), a reason right less than a third
     of the time there flags it only with a second reason agreeing: clef guessed, signs
     doubtful, rhythm guessed, columns re-timed, a mark the print lacks, accidental unread,
     unprinted pitch, heads dropped, untimed notes, missed staff. The bar's length, heads
     unread, the reader unsure, voices packed, split parts and one hand read again still
     flag alone. `MUSICPDF_WEAK_ALONE=1`: as before. The rates come from the 13 sets
     themselves (s9-all and pf2), so they are fitted, not held out.
   - **Flags, all 13 sets** (`compare.py s9-all s11-all`, pf2 for the born-digital four):
     1306 -> 993, on a wrong bar 41% -> 51% of the time, wrong bars caught 531 -> 504.
     Real scans 20 -> 15 (6 caught, the same), real photos 25 -> 14 (5, the same), iPhone
     166 -> 87 (39 -> 32) and 133 -> 83 (25, the same), old prints 390 -> 359 (257 -> 250).
   - Two further cuts measured by the born-digital session, not taken
     (`/internal/sheets-test/work/flagnotes/README.md`): "bar length" where staves only end
     early, and the timing reasons counted as one witness on bars read the same. Together:
     801 flags, 61%, 487 caught.
   - A double flat stands on the staff by its bowl, as a flat does (`signs._pitch_y`): it was
     taken by its middle, a third of a space low (Chaminade bar 2, and one OpenScore scan bar).
   - "A dot past a chord" removed: with it or without it, not one bar changed on the
     born-digital sets.
   - Bars right otherwise unchanged; no set lower (OpenScore scans 396 -> 397, born-digital
     OpenScore 436 -> 438).
22. **Our own reader at least as Audiveris, and one voice a beam** (2026-12-19). In what
   ships: at each time a note going on under a voice's beam joins that voice first
   (`rebar._voices`), and a C clef inside a bar is read by its height: +7 bars (old prints
   +2, Mutopia +5), no set lower, flags unchanged. In the reader with no Audiveris
   (`dev/own`, not in the app): every bar written however it reads, ties, grace notes,
   clefs and time signatures inside a line, parts by the line: 74% -> 83% of bars right,
   above Audiveris alone on the iPhone sets, real photos and old prints, level with what
   ships on real photos. Details in `dev/LEARNED-READER.md` ("At least what Audiveris does").
23. **A bar's timing as one search; no switches left in the re-reader** (2026-12-21). The
   timing of a bar was a pile of tries in a fixed order, each behind its own switch. Now
   `rebar._assemble` is one search over the bar's columns: each column starts when the
   first note still sounding ends, or beside the one before it at a small cost. Each note is
   read as printed or misread at a cost. Every finished reading is checked once (`_holds`),
   and the cheapest wins, as printed before misread. `read_bar` reads a bar once (then with
   faint heads, then loose), not up to five times. Parts measured as worth nothing were
   taken out. rebar.py: 2337 -> 2193 lines, 74 environment switches -> 0. Full run, all 15
   sets (11,108 bars): ours 10283 -> 10287, what ships 9960 -> 9965. Gained on both routes:
   Chopin 28-17 bar 74 and Rimsky-Korsakov op. 11-2 bars 11, 19, 75, 83 (the scans). Lost on
   ours: Chopin 28-22 bar 39 (scan, a head two voices share, its second stem unseen). Flags
   unchanged; speed unchanged (CPU time within 1%). With our reader's short cleanup path
   (`fixup.fix_own`, 409e982) under it, ours reads 10292, no set below 6e9375e. Details and the measurements of every
   part in `dev/LEARNED-READER.md` ("A bar's timing as one search").

## 2026-12-16 (early morning): real answer keys, and what fails on them

New test material with answer keys (`/internal/sheets-test/real/README.md`; scratch tools for it
listed below). The owner asked for ordinary-looking printed music, not handwriting or wrecked photos:
- `real/polish/`: 109 old printed piano pages (PRAIG scans, ~180 dpi) with MusicXML keys (btrkeks),
  matched by image. License non-commercial: evaluation only. Pages 008 and 015 carry pencil marks.
- `real/gphotos/`: 81 real iPhone photos of 10 printed pages (flat, shadow, on a stand, curled,
  curled + shadow, at an angle; `raw/real.txt`), and the 10 pages' own PDFs (the "print twins").

What fails, measured (scratch tools in `$S/tools`: `xkinds2.py` kinds + note recall, `split.py`
detection vs rhythm, `missfeat.py` missed notes by feature, `clefkey.py`, `linecov.py` staff-line
continuity after the cut, `bend.py`/`persp.py` staff shape on photos, `abbars.py` A/B by bar):
1. **Pages with no time signature** (a middle page; two old prints' pages in three) got no meter,
   so every rhythm repair and the re-reader stood aside. `fixup._infer_meter`: the bar length most
   staves agree on (x/8 if eighths beam in threes). Real scans 100 -> 105/121, photos 74 -> 83,
   Polish 102 -> 118/565; born-digital identical. (3aa953e, on main)
2. **Photos: the page's curl and slant, not the print.** Flat/shadow/stand photos read 90-93%,
   as their print twins (92%); curled 45%, curled + shadow 22%, angled 61%, always the first and
   last systems. (a) The straightening's staff samples need a line level over ~85 px; a curl's ends
   climb more steeply, so they were never straightened: `photos._follow` follows each staff out to
   its ends in narrow steps (MUSICPDF_FOLLOW_STAVES). Curled 44.9 -> 61.3%, curled + shadow 22.1 ->
   52.3%, flat unchanged. (b) At an angle the far staves are a third shorter (staff height 50 -> 80
   px down the page, the reader takes one size per page): `photos._even_staves` stretches rows so
   every staff is as tall as the tallest, only where height grows steadily down the page
   (MUSICPDF_EVEN_STAVES).
3. **Old prints: faint ink broken by the cut.** Polish pages split in two kinds: 2-11% of notes
   missed vs 23-69%. The bad ones are those whose staff lines break in the black-and-white cut
   (49-94% of lines broken vs 0-16%): the reader then loses its systems (one-staff systems, a piano
   split into parts, keys read 0 in them, a G clef as F3). Stems at 180 dpi are pale too.
   `omr._pale_strokes` (picture pages; MUSICPDF_STROKES): long upright and level runs of gray kept
   whole. Stems taken with their gray edge only where no black stroke is (a black stem thickened by
   its edge read as two on photos: doubled heads); staff/ledger lines as thin ridges (darker than
   the paper either side, so a shadow is not one). Notes read 76.6 -> 80.3% (page 010: 6 -> 15 bars
   read), bars about even (those pages fail in other ways too).
4. **Multi-bar rests** on born-digital parts were read as one bar (12 of the print twins' 20 wrong
   bars): `fixup._multi_rests` writes them out from the PDF's digits above the staff (also when the
   reader ran the rest into the next bar). Twins 305 -> 312/331. (1fcc6fd, on main)
5. Tried and dropped: a rest then two beamed eighths as an unmarked triplet (Polish canon +1, but
   Bach's arioso beams plain eighths r,2,r,r,3: -1); stems filled only at their darkest middle
   (Polish 118 -> 86: the reader drops one-pixel stems).

Left on old prints after these: wrong timing on well-read pages (94% of notes read, 69% at the right
time: dots, flags, unmarked triplets, a missed note shifting its voice), clef changes on the lower
staff read in the old clef, faint 8va lines, key signatures partly missed on one line (page 016:
1 sharp read for 4 on the first line). Gallagher p3's photo: Audiveris (mp7) crashes on a brace whose
second staff it lost; fixed in the fork's release mp8 (setup installs it on Windows and Linux;
Macs keep mp7 until GitHub's macOS runners build it).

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
