# A learned reader for any page: plan (2026-12-11)

Goal: read any printed music a user submits (a PDF from any program, a scan, a phone
photo) without depending on the program that made it. Handwriting is not a goal yet.

## Decision

**A fully convolutional symbol detector, then assembly by rules.** It is not an
end-to-end transformer, and not a new classifier inside Audiveris.

- The page is scaled so a staff space is 12 px. Staves are found first by the classic
  method (`reader/staves.py`, `clean.find_staves`), and scale is no longer a problem.
- A small U-Net (about 3M parameters) predicts per pixel:
  - a center heatmap per symbol class (CenterNet: one peak per symbol), plus box width
    and height;
  - masks for line-like marks: staff lines, ledger lines, stems, beams, barlines,
    slurs/ties.
- Symbols are named by SMuFL code point. The detector's output is exactly what
  `pdftext.PdfText.music` gives for a PDF made by a notation program: `[(x0, y0, x1,
  y1, code)]` per page. So every check in `signs.py` (clefs, keys, times, accidentals,
  rests, dots) and `fixup.py` works on scans and photos too, unchanged.
- Inference runs on CPU through ONNX Runtime (MIT licence, no torch in the installers):
  about 1–3 s a page. The model code is ours, so we avoid an Ultralytics/YOLO
  dependency and its AGPL.

Why not the alternatives:
- **A CNN in place of Audiveris's glyph classifier** (a 110→149→149 MLP on moments).
  It is cheap, but Audiveris fails on photos earlier than classification: binarizing,
  staff and stem finding, segmenting glyphs, losing line headers.
- **End-to-end image → notation** (Sheet Music Transformer, Legato-style models). These
  need far more GPU time than our budget and a large model at inference. They can also
  invent notes, and their errors are not localized, so our checks could not repair
  them.

## Training data: no hand labels

A PDF made by a notation program labels itself:
- each notehead, rest, clef, accidental, digit, flag and dot is a font glyph with its
  box and code (`pdftext.py`; LilyPond via its encodings);
- staff lines, stems, beams and barlines are vector paths, sorted by shape.

So we render many scores, read their labels from the PDF, rasterize, and degrade them.

Sources (training never uses any test or held-out piece; exclude by composer and title):
- OpenScore Lieder, CC0: 1,352 songs, minus the 33 in our sets (`tree.json` lists
  them). They are rendered with MuseScore in several music fonts (Leland, Bravura,
  Petaluma, Emmentaler-like) and staff sizes.
- Our random score generator (`gen.py`, kept in `/internal/sheets-test/harness`),
  engraved by our own engraver (`engraver/`).
- Mutopia LilyPond PDFs (check each piece's licence). DeepScoresV2 is optional (check
  its licence first).

Degradation: `degrade.py` produces scan, photo and hard-photo versions. The same warp
must be applied to the label maps, so `degrade.py` has to return its transform. Some
pages go through `photos.py` straightening, the way the app sees them.

## Training run (Runpod: prepaid, never top up; $8.16 on 2026-12-11)

- Data generation on CPU (pod vCPUs). Training on one RTX 4000 Ada class GPU (about
  $0.28/h), mixed precision, 512 px tiles. Expected: about 10 h, $3–4, keeping about
  $2 in reserve.
- Follow the memory rules for pods: announce the cost first; start an in-pod watchdog
  before anything else; checkpoints every 15 min that a restart resumes from; sync
  results to `/internal`; the pod deletes itself at the end or on a hang.
- Output: `reader_model.onnx` plus the class list. Size the model so the ONNX file is
  under 15 MB.

## Bringing it in, in stages (each kept only if it passes Evaluation below)

1. Detector glyphs go to `signs.py` for pages with no PDF glyphs (scans, photos, PDFs
   made of pictures). **In (2026-12-15).** Alone it changed little on real pages (real
   1928 scans 76 -> 75 of 121 bars, their photos 61 -> 62).
2. Detector noteheads recover heads the reader missed and drop false ones (it already
   has `_dropped_heads` and untimed notes to hook into). **Begun (2026-12-15):** a head
   printed where the reader saw none, at a chord's time and of its note value, joins the
   chord (`signs._add_chord_notes`), pitched in steps from the chord's heads the reader
   saw beside it (pitching it from the staff lines instead put it a step off on bent
   photos: photos fell 61 -> 45). With two other sign rules (a part's staves carry one
   key; a time signature read as a bar of notes is dropped) real scans went 76 -> 87 of
   121 bars (SER 14.6 -> 12.5%), their photos 61 -> 67; development sets unchanged or up.
   Dropping false heads is still to do.
3. Our own assembly works from detections: heads to stems, beams to rhythm, voices,
   with bar arithmetic as the judge. Audiveris becomes the fallback, then goes. It
   exists as the re-reader (`rebar.py`), so far used only on bars in doubt. The plan for
   the rest of this stage is in "Stage 3: our own reader" below.

## Evaluation

- The held-out set is `/internal/sheets-test/heldout`: 20 OpenScore songs and 14
  Mutopia pieces, each clean, as a scan and as a photo. **Never debug on it, only
  score.** `run-baseline.sh` measures main at 7591147 with reader mp7.
- The development sets (the scratchpad and `/internal/sheets-test/harness`) are for
  finding and fixing problems.
- A change ships only if the held-out score rises and no development set falls.

## Stage 3: our own reader (plan, 2026-12-18)

The aim: read every bar ourselves, at least as well as Audiveris does and then much
better, and drop Audiveris once nothing depends on it.

### What the measurements say (kept readings, every bar re-read: `MUSICPDF_REBAR=all`)

`$S/tools/ownvs.py` compares the reader's reading (`REBAR=0`) bar by bar with ours on
every bar we can read (`REBAR=all`):

| Set | bars | Audiveris alone | ours read | where they differ: ours right / Audiveris right | gave up: Audiveris right |
|---|---|---|---|---|---|
| Real scans | 121 | 94 | 113 | 14 / 0 | 3 of 8 |
| Real photos | 121 | 88 | 114 | 15 / 2 | 2 of 7 |
| Old prints | 556 | 109 | 271 | 103 / 6 | 28 of 274 |
| Simulated scans, OpenScore | 410 | 382 | 402 | 15 / 3 | 7 of 8 |
| Simulated scans, Mutopia | 545 | 378 | 343 | 14 / 0 | 121 of 202 |

1. **Where we read a bar, we read it better.** Of 250 bars read differently, ours was
   right in 161 and Audiveris in 11. Bars both read the same are right 89% of the time.
2. **Coverage is the gap.** We give up on 499 bars of these 1753. On old prints
   Audiveris is wrong on those too (28 of 274 right). On the Mutopia scans it is not
   (121 of 202 right): there Audiveris still beats us outright.
3. **Why we give up.** On old prints: does not add up ~128, stem not seen ~92, grace
   notes ~49 (left for review by hand: the owner's call), and pol005 has no meter. On
   the Mutopia scans: does not add up 216, nearly all in four pieces. Rimsky-Korsakov is
   in 2/4 with triplets throughout and no 3 printed, quarter-plus-eighth ones
   included. Minuit, chrétiens misses one dot.
4. **Audiveris's frame is good.** Its staves, systems and bar lines give the right number
   of bars on every real scan and photo and on 14 of 19 old pages (`$S/tools/layout.py`).
   `reader/staves.py` (our older rule-based finder) splits systems and finds half the
   bars on old prints. So the frame stays Audiveris's until the detector's own staff and
   barline masks can match it.
5. **A bar that adds up is the judge.** Every fallback that helped (a second dot dropped,
   a half note read filled, unmarked triplets, faint heads, faint stems) is one
   alternative explanation tried in a fixed order.

### Steps, each kept only if no set loses

1. **One search in place of the fallbacks.** When a bar does not add up, try the likely
   corrections, each with a cost: a dot added (cheap where the detector saw a faint
   one), a dot dropped, a filled half note, a beam more or less, a bar of triplets, a
   run of triplets, a faint head. Try single corrections first, then pairs. Take the
   cheapest; give up when two equally cheap ones disagree. This replaces the chain, and
   covers what it misses (Rimsky's bars, missed dots).
2. **Missing stems.** Planned as following the gray page from a head's edge. Measured
   instead (`$S/tools/stemless.py`, 53 stemless heads on 7 old pages): half were heads
   of the next or previous system, pulled into this one by the 6-space reach (fixed:
   a sign goes to the nearest staff on the page, unless its ledger lines lead to this
   one). A fifth were notes on ledger lines whose stem the mask sees only inside the
   staff (fixed: such a stem, in the head's stem column, is joined to it). The
   detector's own stem confidence shows the rest as broken pieces, so no new image
   reading is needed yet.
3. **Ours first.** Re-read every bar (`REBAR=all`), keeping Audiveris's reading only where
   ours gives up. This changes the default from "doubt", so it goes to the owner with
   the numbers. At this point Audiveris supplies the frame, lyrics, ties, slurs and
   text, plus notes where we give up. **Done 2026-12-18, the owner approved:** bars not
   in doubt are read only as printed (no misreading supposed there); +42 bars over
   "doubt" on commit 1's code, no set lower, 0.05-0.09 s a page (STATUS item 19).
4. **Our own frame.** Barlines from the detector's barline mask within Audiveris's staves,
   checked against its stacks: fixes bars merged where a tie meets a barline on photos
   (+18 on 12 pages measured with the tie cut), and the old prints' bar-count misses.
   Then staves and systems from the staff-line mask, and parts kept the same from line
   to line (four old pages get a phantom third part from Audiveris).
5. **The rest from our own reading.** Ties and slurs from the slurTie mask; lyrics and
   words by our OCR (`ocr.py`, now used for chord names); dynamics from the detector.
   Born-digital pages give the same symbols from the PDF (`pdftext`, `pdfshapes`), so the
   same reader serves them.
6. **Audiveris out**, when our coverage and the frame match it on every set: one engine,
   no Java in the installers, a faster run.

### Step 4, first measurements (2026-12-18)

A frame from the masks alone (`dev/own/maskframe.py SET`): staves are five staffLine-mask
runs a space apart; barlines are barline-mask strokes, plus stem-mask strokes that start
on a staff's top line and end on a bottom line with no head at either end (the detector
drew one Gallagher barline as a stem); a column with no note or rest since the last one
ends no bar (a repeat sign after the clef); systems are the staves a stroke joins.
Staves, systems and bars per system against Audiveris's:

- **Real scans and real photos: 14 of 14 pages the same as Audiveris** (121 bars each).
- **Old prints: 8 of 19 pages the same.** Ours has the right bar count on pol004 and
  pol018, where Audiveris merges bars (pol018: 25 against its 20). It fails where a
  piano's two staves are joined by nothing but the brace: old prints stop each barline
  at its staff, and the detector finds no brace on them (pol007: none at all). Faint
  barlines are missed too (pol006: 42 of 48). Broken staff lines give staves that
  seem to start mid-page.
- The detector's output on a borderline stroke changes with the staff space it is
  given (19.9 against 20.2 px lost one barline): pass the page's median space.

On old prints the frame is the largest blocker left. The re-reader gives up on whole
parts on 7 pages (about 200 part-bars) because Audiveris cut a two-staff system into
one-staff systems or made a phantom part: pol002, 004, 005, 007, 010, 015 and 018 score
1 to 9 bars. Next are grace notes ("small head", pol017 and pol019, about 33 bars; left for
review by hand, the owner's call) and bars that do not add up (about 110). What the
frame needs next: systems from the left edge (the line's opening stroke or brace),
staves the same in number on every line of a page, and barlines found where the masks
miss them by looking at the image (a stroke exactly a staff high, thin, no head at
either end).

Second pass, the same day: a staff spans the union of its lines (old prints break them),
and loose staves are joined into the page's usual system size where their spacing is that
of the whole systems. **Old prints: right bar count on 13 of 19 pages** (Audiveris 14), and
right on every page where Audiveris's frame is broken: pol007 (4 systems of 2 staves, 3
bars each; Audiveris cut two systems in one-staff halves), pol015 (28 bars, Audiveris 24),
pol018 (25, Audiveris 20), pol004 (35, Audiveris 34). Ours still misses faint barlines
(pol006 45 of 48, pol016 39 of 41) and joined two systems on pol010.

**Next: a page read wholly by us where Audiveris's frame is broken.** Audiveris's broken
pages show it: one-staff systems on a page of two-staff systems (pol007, pol015, pol018).
On those three pages it gets 8 of 65 bars right. Needed: from our frame, a score skeleton
(parts from braces, clef, key and time from the detector's signs at each line's start,
measures from the bar columns), then `rebar.read_bar` on it with no reader heads (it takes
`system.staves`, `stacks` with left/right, `staff_parts`, and reads clef, key and meter
from the skeleton's attributes). This is the first page with no Audiveris in it, and the
same path later serves every page.

**First prototype, the same night (`dev/own/ownpage.py SET PIECE...`):** our frame, a
skeleton (a page of two-staff lines is one keyboard part; clef, key and a stacked time
signature read from the signs before each line's first head; with none printed, the bar
length most bars fit, `rebar.bar_fits`), every bar read by `rebar.read_bar` with no reader
heads, judged as `flags.py` judges a run. Bars right, against Audiveris plus every repair:

| page | ours, no Audiveris | Audiveris + repairs |
|---|---|---|
| pol015 | **16 of 28** | 6 |
| pol018 | 5 of 25 | 1 |
| pol007 | 2 of 12 | 1 |

What keeps it low: "stem not seen" (13 bars on pol018, 5 on pol007), and head positions in
tight chords. pol007's bars 1-3 are right but for one bass chord note a step off. The
Audiveris path places such heads from Audiveris's own heads (`seen`), and this path has only
the detector's boxes. Fixing those two, then running it on every page whose Audiveris frame
is broken, is the next step.

### Where it stands after step 3 (2026-12-18, night; main 3dd94e6)

Every bar re-read (the default now), against Audiveris with our other repairs and no re-reader
(`$S/tools/ownvs.py ha7z-0 s9-all`, the 9 scan, photo, old, simulated and song sets, 4526
bars): bars right 3547 (78%) -> 3890 (86%). Ours reads 83% of bars and has 93.5% of those
right; Audiveris has 85% of the same bars right. Where they differ, ours right 361, Audiveris
55. Ours gives up on 746 bars (16%), and Audiveris has 354 of them right: what dropping it
now would cost, with lyrics, ties, slurs, dynamics and the frame.

Why it gives up, on all 13 sets (`$S/tools/giveup.py SET OUT`, then `giveup_tally.py OUT`:
part-bars, the first reason `rebar.WHY` heard; "Audiveris right" is its reading, kept there):

| reason | part-bars | Audiveris right | most on |
|---|---|---|---|
| does not add up | 780 | 63% | Mutopia (PDF 192, simulated scans 172), old 114, OpenScore PDFs 88 |
| no staff for the part | 742 | 52% | old 208 (frame broken), the owner's song 149 (split parts, harmless), Mutopia 266 |
| small head (grace notes, by hand) | 113 | 0% | old 47 |
| heads of two shapes on a stem | 55 | 76% | MuseScore PDFs 25 |
| stem not seen | 40 | 0% | old 36 |
| nothing seen on a staff | 37 | 97% | iPhone 34 |
| no clef | 33 | 42% | old 17, iPhone 15 |
| a triplet's notes not found | 31 | 39% | Mutopia, OpenScore PDFs |

So: "does not add up" is where Audiveris still earns its place (490 part-bars right), then
the frame. On iPhone photos, what is left is small: 74 bars that do not add up, 34 staves
read empty (a whole-bar rest the detector does not see?), 15 with no clef.

### Our reader with no Audiveris, on every set (2026-12-18, late night)

`dev/own/ownpage.py SET` on all 226 pieces (7208 bars; one process a piece, six at a time:
about 17 minutes), `dev/own/own_tally.py OUT` to sum. Born-digital sets read from the image
here, not the PDF. Four fixes to the prototype on the way, +267 bars and none lost:

- every line opens with a clef: the likeliest clef sign at its start, however faint (an alto
  clef at 0.34 was ignored and the line read in treble), alto or tenor by height;
- a line where no key signature is read keeps the last key only if the detector half sees
  its accidentals there (keeping it always cost real changes to C: Mahler, Schumann);
- a number over a bar with no head, away from the line's start, is a multi-bar rest of that
  many bars (the detector reads the number, 0.96, and misses the bar under it);
- notes after a line's last barline found: the staff's end closes their bar.

| set | ours, no Audiveris | Audiveris alone (no re-reader) | what ships |
|---|---|---|---|
| iPhone 1 | 1220 of 1357 (90%) | 1240 | 1270 |
| iPhone 2 | 1218 of 1324 (92%) | 1232 | 1269 |
| old prints | 197 of 530 | 109 | 253 |
| the owner's songs | 45 of 51, 32 of 41 | 9, 15 | 50, 37 |
| real scans, real photos | 83, 84 of 121 | 94, 88 | 109, 105 |
| OpenScore (simulated / PDF image) | 266 of 410, 288 of 466 | 382, - | 397, 438 |
| Mutopia (simulated / PDF image) | 252, 248 of 545 | 378, - | 401, 425 |
| MuseScore set, set 3 | 603 of 727, 823 of 970 | - | 710, 969 |
| all | 5359 of 7208 (74%) | | 6433 (89%) |

Ours alone beats Audiveris alone on 57 of the 140 scan and photo pieces and ties on 17. Where
it falls behind: a bar it cannot read is empty, with nothing to fall back on (949 part-bars
"do not add up"); 51 pieces still have the wrong bar count; parts are guessed from the line
pattern (voice and piano lines, a part's staff missing on some lines).

Why ours does not add up where Audiveris's reading does (`dev/own/addup.py SET OUT`,
`addup_tally.py OUT`: our events against Audiveris's chords, staff by staff, 11 sets):

| cause | part-bars | Audiveris right |
|---|---|---|
| triplets with no 3 printed (Rimsky-Korsakov, Tchaikovsky, Minuit) | 241 | 70% |
| a sign too many or a chord split (old prints) | 104 | 28% |
| the bar is short as printed (pickups, bars split at repeats) | 88 | 84% |
| a beam not seen (Fauré: one stem through both staves, the beam above) | 87 | 87% |
| a note or rest not seen | 80 | 39% |
| every length right, the voices do not fit | 76 | 67% |
| a dot not seen | 35 | 37% |

"No staff for the part" (742 part-bars) was mostly not a give-up: ~73 a part not printed on
that line, ~384 Audiveris numbering one instrument differently line to line (read under the
other number, joined at the end), ~285 a broken Audiveris frame (arioso, lcme, pol002-018).

Bars Audiveris had right and ours (re-reading every bar) wrong: 12 of 4526 (`ownvs.py` with
LIST=lost, `lostbars.py`): 4 heads a step off on curved photos and 1 sharp not seen (first
counted as "5 accidentals": the accidental rules are Audiveris's own, the key and each sign
carried through the bar), 3 notes far out on ledger lines missed, 2 dotted rhythms a
sixteenth late (pol019), 1 a third off (pol009). 40 more differ but are both right
(lengths, voices or ties, which the judge does not score).

### At least what Audiveris does, then more (2026-12-19)

The owner's steer: where ours is worse at something, do it the way Audiveris does at least,
then build on that. So wherever ours gave up, a score of our own (`rebar.OWN`, set by
`ownpage.py`; the shipped path keeps Audiveris's bar there) now writes its best reading, and
what Audiveris reads that ours did not read at all is read:

- **every bar written**: a bar that holds together no way it is read is written as it
  stands (`rebar._loose`: each column when the first note sounding ends, voices as they
  chain), as Audiveris writes one; a small head is a grace note (written before its note);
  a head with no stem seen gets the usual one (up from a low head); a stem's two head
  shapes take the surer one; a 3 with no notes it fits, or a sign we do not know, is
  passed over; the key's signs ahead of the first head where they do not follow the clef;
- **ties** (`reader/ties.py`, then `dev/own/ties.py`), from the detector's tie-and-slur mask: an arc from a head
  (or past its dot) to the next head of that pitch on the staff, its ends up to a space and
  a half off the heads' middles; one left at a line's end goes on to that pitch at the next
  line's start; the note tied on takes the first's alteration. An arc to a note with an
  accidental of its own is a slur (D to D sharp). Chopin 28-22: 35 ties, Audiveris 34;
- **clefs and time signatures inside a line**: a clef holds from where it stands until the
  next (at the next bar when it stands past the bar's notes); a stacked time signature at a
  bar's start changes the meter there. A C clef inside a bar is tenor or alto by height
  (`rebar.clef_at`; the shipped path gave up on it);
- **one voice a beam** (`rebar._voices`, `MUSICPDF_BEAM_VOICES`, shipped path too): at each
  time, a note that goes on under the beam of a voice's last note is placed first, so a
  quarter of another voice cannot take its place. This is what kept Rimsky-Korsakov's
  unmarked triplets from reading: the "bar of triplets" guess timed them right and the
  voices then fell apart;
- **parts by the line**: staves over the usual count are a part that joins on that line (a
  voice over the piano), each its own, so the piano's right hand no longer takes the left
  hand's clef (Taint p1); a line short of staves keeps the lowest parts; the line's key is
  the one most of its staves show (a tie: the one with signs).

Measured with the detector cached (`dev/own/foundcache.py`, `dev/own/ownc.py`: a pass over
all 226 pieces in about four minutes, six at a time), against the same code before:

| set | before | now | Audiveris alone | what ships |
|---|---|---|---|---|
| iPhone 1 | 1220 | **1268** | 1240 | 1270 |
| iPhone 2 | 1218 | **1258** | 1232 | 1269 |
| real phone photos | 84 | **105** | 88 | 105 |
| real scans | 83 | **105** | 94 | 109 |
| old prints | 197 | **285** | 109 | 253 |
| the owner's songs | 45, 32 | 45, 35 | 9, 15 | 50, 37 |
| OpenScore scans / PDF image | 266, 288 | 331, 356 | 382, - | 397, 438 |
| Mutopia scans / PDF image | 252, 248 | 326, 328 | 378, - | 401, 425 |
| MuseScore set, set 3 | 603, 823 | 639, 906 | - | 710, 969 |
| all (7234 bars) | 5359 (74%) | **5987 (83%)** | | 6433 (89%) |

Ties alone are worth 92 bars, one voice a beam 102. Ours alone now beats Audiveris alone on
74 of 140 scan and photo pieces, ties 32 and trails 34 (before: 57, 17, 66). The shipped path, with the voice rule
(`compare.py s11-all s12-all`): +7 bars (old prints +2, Mutopia +5), no set lower.

What is left, by piece: Fauré (11 of 48: one stem through both staves, the beam between),
Tchaikovsky op. 37 (46 of 103: sextuplets across the staves, a 6 we do not time), Minuit,
chrétiens (2 of 32: each triplet's first is a rest we do not see, so all its notes come a
third early), arioso (our frame cuts its lines), Mahler (56 of 74). On born-digital pages
ours reads the image here; the shipped path reads the PDF's own drawing.

**Does our reader know when it is wrong, and should Audiveris back it up?** (`dev/own/hybrid.py
OWNRUN`: ownpage.py now lists each piece's unsure bars, those a part of which was written as
it stands, guessed or not read.) Bars it reads cleanly are right 91% of the time (95-97% on
iPhone and OpenScore), unsure ones 34%; 1074 of 7234 bars are unsure. Ours where clean and
the shipped bar where unsure: 6326, against 6433 for what ships and 5987 ours alone. That
wins on iPhone 1 (+16), iPhone 2 (+4) and old prints (+31) and loses elsewhere: what ships is
already the other way round (Audiveris's frame, our reading of each bar, Audiveris's bar
where ours gives up), and on clean prints Audiveris's frame (bars, parts, clefs, keys, ties)
is the better one. Choosing per piece the better of the two would reach 6559 (+126): the
target is to tell, page by page, whose frame to trust. On the 87 pieces ours reads with no
unsure bar, ours alone has 2160 right against 2173 shipped: Audiveris could be skipped there
for 13 bars.

Tried and dropped: a bar's notes past its end placed by where they stand (+1 bar on Taint
p4, and it squashed the long bars of scale exercises, lcme, that print a time signature).

**Where Audiveris is right and ours is not, by cause** (`whyworse.py`, the 465 bars what ships
has right and ours alone not, answer-key sets): the same notes at other times 35% (Fauré,
Strauss, Mahler: stems through both staves, voices), a pitch or two off 15%, a clef or many
heads shifted 14%, notes extra 7%, bars cut or joined otherwise 6%, notes missing 3%. Few
are the detector's: most are where a head is placed and when it sounds.

Two of the shifted kinds, fixed (+64 bars, 2 lost: 6049 ours alone):
- A staff whose high chords run over ledger lines for a whole line (Feeling Good): the
  ledger lines close into long lines a space above the staff, and the frame took the first
  five as the staff, so every head sat two steps low. Of a run of more than five lines so
  spaced, the staff is the five longest together (`maskframe.FIVE_LONGEST`).
- A key not read on curved photos: the clef there is not always seen, and the key starts
  where it would have ended, past the 3 spaces looked at. Where no clef is seen, the key is
  looked for 5.5 spaces in; and each sign must stand where the key's next one stands for the
  line's clef (`ownpage.KEY_PLACES`), so a note's accidental is not taken for a key (+19 of
  the 64). Tried first: a line keeps the last key unless naturals are seen (+38 on the
  iPhone sets, but -40 on prints where the key does change to C with the naturals missed).

Then the timing ones and the octave lines (6049 -> 6149 ours alone, 4 bars lost):
- A stem from one staff's heads through the other staff's chord to the beam past it (Fauré:
  the right hand's chord written across both staves, one stem): stems are taken over the
  system's height, pieces joined across a gap a head fills (up to 2.2 spaces), and a stem
  running on past its heads both ways has its free end where the beam is
  (`rebar.CROSS_STEMS`). Fauré 11 -> 31 of 48 (both copies).
- Triplets with their 3 not seen (a 3 at 0.47 where 0.5 is sure, the next not found):
  unmarked threes may now be followed by a plain beat (an eighth and a rest:
  `THREES_THEN_PLAIN`); threes running from one staff into the other, a beam joining the
  two, are cut as one run (`CROSS_THREES`); and on a page that marks triplets somewhere,
  "runs of triplets" costs 0.8, not 1.0, so it beats "a black head read hollow" (1.2) by
  more than the 0.25 that leaves a bar undecided (`THREES_MARKED`). Strauss 21 -> 35 of 56.
- Octave lines: the shipped path's `octaves.find` (dashed lines over a staff led by 8va,
  (8), 15ma) run on our own frame, the notes under each moved up (`ownpage.OCTAVES`).
  Feeling Good 78 -> 112 of 120, old prints +8; Debussy's Cloches -1 (both copies).

What is left where Audiveris is right and ours is not (`whyworse.py own17 s11-all`, 361 bars,
from 465): rhythm 32% (Fauré, Strauss, Mahler, the WTK prelude, Gymnopédie: voices), several
things 21%, shifted 15% (the octave lines, now fixed), extra notes 9% (iPhone photos),
a pitch a step off 9%, bars cut otherwise 8% (old prints). Tchaikovsky op. 37 (49 of 103) is
dense polyphony, three voices in a staff, not cross-staff sextuplets as first thought.

The "notes extra" on the iPhone photos were bars joined: the same barline lost on every photo
of a piece. It was found, then dropped for holding no note, the notes looked for only two
spaces past the staff: a bar of high notes on ledger lines held none. Five spaces
(`maskframe.MARK_REACH`): +56 bars, none lost, 6205 ours alone; iPhone 1322 and 1289 against
1270 and 1269 shipped.

Shipped path with all of these (`compare.py s12-all s14-all`): +7 bars (OpenScore +5, Mutopia
+2), no set lower. Tried and kept off: a longer gap (3 spaces) for a stem through a head
between the staves: Fauré 31 -> 41 of 48, but 15 bars lost over 12 other pieces (a treble
stem down and a bass stem up joined), even with the gap required to lie between staves
(`rebar.THROUGH_GAP`, 2.2). Also tried: tuplets other than 3 (2, 4, 5, 6, 7, the number
read as n notes in the time of 3 or 4) in our own reader: +4, -2; not kept.

**If the detector reads everything right, why any errors?** Measured: our reader given the
PDF's own signs and strokes (`OWN_EXACT=1`: pdfread.found, as the shipped path gets them on a
born-digital page), a detector that misses nothing, reads 2194 of the 2708 bars of the four
born-digital sets right; with the detector, 2323. The errors are in what is made of the signs:
the frame, parts, voices and timing. And of the 122 bars, in rhythm, what ships has right and
ours alone not, 114 were bars our reader could not make add up (written loose).

**Why Audiveris times some bars better: it times a piano's two staves together.** Ours made a
part of each staff when a line had other than two staves, so a voice over a piano was three
parts and each hand was timed alone: no column of the other hand to start a note with, no
beam across. Now the staves a brace joins at the line's start are one part (`ownpage.BRACED`):
+57 bars, 3 lost, 6259 ours alone; Fauré 31 -> 46 of 48 (what ships has), Mahler 57 -> 65.
Tried: every staff of a line one part (Audiveris's slots run over the whole line): +6, -14,
a bar then fails when any one staff does.

Then, bar by bar on the pieces left (6259 -> 6302 ours alone, 2 lost):
- Two stems meeting tip to tip between the staves (Bach's prelude: the right hand's stem
  down, the middle voice's up) were joined into one, the upper note taking the lower one's
  flag. Between two staves a join needs a head in the gap (`rebar.TIPS`): +6, none lost.
- Tuplets other than 3 (2 in 3, 4 in 3, 5, 6, 7 in 4) in our own reader, a 3 seen at the same
  place winning (`TUPLETS_ALL`): Chaminade's duplets; +4, -2 (a stray 2 in Fauré).
- A low octave five ledger lines down (Chaminade's Bb0) was past the 6 spaces a head may
  stand from its staff: in our own reader, out to 9 where ledger lines lead to it
  (`FAR_HEADS`): +11, none lost.
- A 3 printed over one hand's notes is for every note its beam joins (Minuit, chrétiens:
  the two hands take turns under one beam): `CROSS_TUPLETS`, Minuit 1 -> 13 of 32 (both).

Then the Mutopia sets, judged by ear (6302 -> 6390 ours alone, of 7234; ships 6433):
- A head two voices share is one key: a tie from it or to it ties each voice's copy
  (Rimsky-Korsakov's melody note under a run of eighths; before, the second voice struck it
  again). An arc the mask breaks in pieces is joined (0.8 space at most between); then an
  arc over a note of the tied note's own voice is a slur (Ries: a slur from a chord to the
  same chord), of every voice a shared head is in. Rimsky 59 -> 77, Tchaikovsky 49 -> 57.
- A solo part printed smaller over its piano (the arioso's cello, at 0.7): the detector,
  run at one scale a page, half sees its lines. A piece of staff line too short to count
  is followed along the ink (only away from the staves the mask gives whole), and each part
  is read at its own staves' spacing (`rebar._part_spacing`, before: the line's top staff's
  for all). The arioso 0 -> 6 of 48 (the rest: its repeats and endings, and page 3, the
  cello part again).
- A key changed at a barline inside a line (set 3's double bars), shown on two staves at
  least: real03-03 38 -> 41, real03-08 23 -> 27.

Then (6390 -> 6425, ships 6433):
- A line that crosses from hand to hand and back (Tchaikovsky's arpeggios: bass, treble,
  bass, treble) fills the bar as voices of the staves, each starting where the one before
  ends on the other staff (`rebar._crossing`; before, one handover only, the other staff
  filling the bar). Required to be beamed across: pol002 lost what it won (an old print's
  line handed over unbeamed), so not.
- Triplets "simile" (the 3 printed over the first groups only): every note and rest of the
  marked ones' value; with none marked in the bar, the bar's shortest beamed value. A
  fallback, dearer than the other triplet readings by more than a close call (Strauss
  lost two bars where it tied with them).
- A key change in the line printed with naturals first (Tchaikovsky: A major to E minor,
  the C and G sharps cancelled): the naturals stepped over, each where one of the old
  key's signs stood; naturals alone, a change to no sharps or flats.
Tchaikovsky 59 -> 68 of 103, pol002 8 -> 14, Mahler 68 -> 71 (both sets).
- Heads of two shapes on one unbeamed stem, black all at one end and hollow at the other
  (Satie: the melody's quarter on the stem of a half-note chord), sure of both: two notes,
  each its own length (`SHAPES_APART`, our reader only; before, all took the surer shape).
  Gymnopédie 43 -> 45, gym-plain 45 -> 47 of 47 (6425 -> 6429).
- A voice's staff over its piano, the words between breaking the barlines: the frame made
  it a line of its own (four bars more, the piece's bars shifted). A group of staves over
  another whose barlines stand where its own do, together the page's usual size, is one
  line (`maskframe.ALIGNED`). The owner's songs: Shenandoah 34 -> 38 of 41 (ships 37), the
  first 48 -> 50 of 51 (ships 50). 6429 -> 6435.

Ours alone is now above Audiveris alone on every set it is measured against (Mutopia
scans 387 against 378), and over all 7234 bars now ahead of what ships (6435 against 6433).
Ahead of ships on the iPhone photos (+52, +20) and old prints (+54); behind on the
born-digital sets, where ships reads the PDF's own symbols (set 3 -37, Mutopia -39,
MuseScore -18, OpenScore -10), and the simulated scans (Mutopia -14, OpenScore -7).
What is left is spread thin: a flag the detector
misses where it touches the next stem, dense Strauss and Mahler bars.

### The PDF's own signs for our reader (2026-12-19, the born-digital session)

On a born-digital page our reader should read the PDF's signs, exact where the detector
guesses. Measured on the four born-digital sets (`dev/own/ownc.py`, `OWN_EXACT=1` against 0),
the PDF's signs had read worse: 2317 bars against the detector's 2438. Not the rules: signs
the PDF route left out or doubled, and the measuring itself.
- **Measuring:** `dev/eval/xbars.py` put `~/projects/transposer` first on the path, and the
  harness's `midibars.py` does the same unless `REPO` is set: modules imported after them
  (`pdfread`, `pdftext`, imported late by ownpage) came from the working copy, not the
  snapshot under test. xbars now takes the code it came with; run ownpage with `REPO` set
  to the snapshot as well as `OWN_REPO`. (Earlier OWN_EXACT numbers above were read so.)
- A triplet's 3, set in text, reached only the shipped path's hook: our reader saw every
  triplet unmarked (+45; `pdfread.THREES`).
- LilyPond sets a head two voices share twice, one on the other: read as a chord's head,
  the voices were not parted (Rimsky-Korsakov 32 -> 82; +54; `pdfread.ONE_OF_TWINS`, on in
  ownpage only: the shipped path lost 2 bars with it).
- Braces: LilyPond's glyphs `brace<n>` (Emmentaler-Brace, older Aybabtu) and braces drawn as
  paths (`pdftext.LILY_BRACES`, `pdfread.DRAWN_BRACES`): `BRACED` parts (Minuit 2 -> 12).
- A repeat's dots are the font's dot: read as a repeat's beside a barline (`REPEAT_DOTS`).
- Older LilyPond's time-signature digits (feta-alphabet, `pdftext.ALPHABET_DIGITS`).

Then (e079d20 and after):
- **Repeats and endings** (`reader/repeats.py`, then `dev/own/repeats.py`): our reader wrote none, and 20 of the 86
  pieces have them. Marks right / extra / missed against the keys' MusicXML: PDF's signs
  46/0/0, detector's 44/2/2, Audiveris 45/3/1. Only the MIDI-judged set can show it in bars
  (the others' keys are not unfolded): arioso 5 -> 14 from the detector, menuet +2.
- A hairpin's thin slanted line was a level beam (`pdfshapes.HAIRPINS`); LilyPond's
  Emmentaler digits (voltas, fingerings) kept as a time signature's only by height; a tempo
  mark's note dropped (`pdftext.DIGIT_HEIGHT`, `TEMPO_NOTE`).
- Every correction open to the re-reader on PDF pages in our reader (`OWN_EXACT_FIXES=1`
  limits them to a printer's conventions, as the shipped path does): +19, Tchaikovsky +11,
  Debussy +4. Found by a swap that, copying the page's signs, dropped `found.exact`. The
  corrections stand in for what this reader does not read yet (cross-staff chords).

**Now 2461 from the PDF's signs against the detector's 2449**: MuseScore 698 (692), set 3
941 (932), OpenScore 429 (428), Mutopia 393 (397). Step 1 done: the PDF's signs read at
least as well as the detector's, and ships unchanged. Still behind on Mutopia: Chopin 28-22
(25 against 31), arioso (10 against 14), pilm, minuit, ries; neither the detector's signs
nor its masks alone bring them level (a mix of small differences).

### Replacing Audiveris: where it stands (2026-12-18, evening; HANDOFF)

The plan, five steps: (1) the PDF's own signs the best input: done (above). (2) Rhythm in
dense music (cross-staff chords...): 43 bars behind on born-digital, 32 of them bars our
reader marks unsure; spread thin, left for later. (3) Words: lyrics done (reader/words.py,
on main 3ec3f27); titles, words and dynamics new (reader/texts.py). (4) Our reader in the
app: done behind a switch. (5) Measure every set, then decide on removing Audiveris/Java.

**What is where now.** Our reader is the package `reader/`: `page.py` (`read(pages, text,
progress)`, ownpage's reading moved here unchanged), `frame.py` (maskframe's frame; its
switches renamed OWN_STEMS, OWN_END...), `ties.py`, `words.py`, `repeats.py`, `texts.py`.
`dev/own/ownpage.py` is the dev runner around it (read_page(d), UNSURE, WHYS, LAST), so
ownc.py and the tallies work as before. In the app: `MUSICPDF_READER=own` makes
`musicpdf.process` call `omr.run_own` (rasterize, then `omr.read_own(pages, pdf, workdir)`):
a born-digital PDF's pages from its own signs, every other page from the detector; the book
goes on through chords.detect and fixup.fix as Audiveris's does. Our unsure bars go into
book.partly (flagged); fixup skips its octave step for our book (`book.own`: we apply them).
Our reader also leaves `book._signs`/`_heads_seen`: without them signs._music empties
book._found and reads every page again (the detector twice on scans; on PDF pages other
switches: -11 bars on OpenScore).

**Measured through the app** (`dev/eval/flags.py run` with `MUSICPDF_READER=own`, the
detector's pages cached; runs `flags/o23`, rebar all; `flags/o23n`, MUSICPDF_REBAR=0, was
still running): 13 sets, 7210 bars: **ours 6462 right, what ships 6459**. Flags: ours 429,
72% on a wrong bar, 2% of right bars flagged, 41% of wrong bars caught; ships 890, 54%,
6%, 63%. Per set ours/ships: gp1 1322/1270, gp2 1291/1269, set3 957/969, ms 669/710,
os5 433/443, mut5 393/426 (MIDI), devmu 397/409 (MIDI), devos 389/397, old 304/265,
photo 112/105, scan 107/109, shen 38/37, song 50/50.
Words (`textscore.py`), ours / ships: OpenScore words 66%/44%, dynamics 71%/75%; set 3
dynamics 96%/68%, titles 27/27 both; MuseScore words 98%/100%, titles 34/34 both; scans gp
words 28%/26%, dynamics 42%/42%; scanned lieder (devos) words 25%/30%, dynamics 42%/73%,
titles 2/12 both. Lyrics: OpenScore 91% (ships 89), set 3 100% (98), scanned lieder 67%
(76), MuseScore 62% (96: Feeling Good's bars, below).

**Next, in order:**
1. Feeling Good (ms), 114/120 alone and 79 through the app: FIXED (OWN_OCTAVE_MARKS). Our
   reader moved the notes under an 8va up but wrote no octave-shift marks; the app's second
   re-read restores an 8va from those marks only, so it read 35 bars back down from the
   staff. Now the marks are written as octaves.apply writes them: 114 through the app. Its
   6 still wrong are our reader's timing (syncopations; bars 78, 80 read as triplets).
   Rerun flown.sh on all sets (snapshot own24): any piece with an octave line gains.
2. o23n against o23, measured: without the app's second re-read the notes are the same
   (6464 right against 6462) but flags go 429 -> 3065, 40% of right bars flagged (fixup's
   flags lean on the re-read agreeing). Keep it, or give our book its own quieter flag
   rule before skipping it.
3. Mutopia (mut5 -33 by MIDI) and the scanned lieder's dynamics (42% vs 73%).
4. Flags: our reader catches 41% of wrong bars against 63%; the unsure bars alone are
   too few. Look at which wrong bars go unflagged (`flags.py show` per reason).
5. An end-to-end check (`MUSICPDF_READER=own .venv/bin/python tests/smoke.py`, real
   detector, no cache) and the held-out set once, then the owner decides on the default.

Tools (scratch, the session's): `/tmp/claude-1000/s/802239685526/scratchpad/` flown.sh
(TAG SET [VAR=VAL]: flags run with our reader, snapshot $SNAP), flownall.sh, showflags.sh RUN,
textscore.py RUN, lyrscore.py RUN, ownr.sh (ownpage alone), ffmain.sh FULL_SHA (moves main
on green CI; give the full sha). Snapshots in /internal/sheets-test/work/snap (own23 = this
commit's code). Detector cache FOUND_CACHE=/mnt/data/claude-cache/musicpdf-found.

### Picked up (2026-12-18, late): steps 1 and 5 measured; the held-out set says not yet

Through the app, all 13 development sets (7210 bars; flags runs o24, o25, o26): 6462 ->
6506 with the octave marks (Feeling Good +35, old prints +9) -> 6508 with the PDF's words
kept while finding octave lines (58a6391: `octaves.find` checks a dashed line's label
against the text layer, and our reader had blanked `book.text` for it, so a "dim. - - -"
read "15" moved Debussy's bass two octaves up) -> **6518** with a first bar read as a
pickup (3798893, `OWN_PICKUP`: Chopin 28-22 and four more marked as Audiveris marks
them). What ships: 6459. `tests/smoke.py` with `MUSICPDF_READER=own`: passes, 6 s
(Audiveris 13 s).

**Held-out set, scored once** (`flags.py run` on its kept readings, REBAR=all, own26 =
3798893; pieces both read; Mutopia by MIDI), ours / what ships:

| subset | bars | ours | ships |
|---|---|---|---|
| OpenScore clean | 650 | 600 | 584 |
| OpenScore scan | 617 | 556 | 492 |
| OpenScore photo (8 kept) | 267 | 243 | 216 |
| Mutopia clean | 995 | 680 | 828 |
| Mutopia scan | 1013 | 679 | 761 |
| Mutopia photo | 956 | 626 | 657 |
| all | 4498 | 3384 | 3538 |

Songs +107, piano pieces -261. The development Mutopia sets are within 27 bars of what
ships, so the held-out pieces hold something they lack; it may not be looked for on the
held-out pieces. Next: a larger development set of Mutopia piano pieces (none of the
held-out ones), its gap to what ships found and closed there, then the held-out set
scored again. Until then our reader stays off by default. Leftover gaps on development
pieces: Chopin 28-22 (two voices in the left hand, beams across the staves), Tchaikovsky
op. 37 no. 1 (sextuplets unmarked after the first bars, across the staves, a head shared
with a flagged bass eighth: one piece's idiom, left), Strauss's Cacilie.

### The piano gap on a new development set (2026-12-18, night)

28 Mutopia piano and harpsichord pieces none of the held-out set's (`/internal/sheets-test/mutopia2`,
from the saved piano listings), clean (`kept/sets/mu2`) and as scans (`mu2s`, degrade.py
scan), the shipped Audiveris's (vendor mp10) readings kept (`harness/binx.py` with KEEP),
answers by MIDI (`kept/sets/mid-mu2.txt`). At first ours 1568 / what ships 1750 of 1949
(scans 1551 / 1697): the held-out gap again. Its causes, each a whole piece or a run of bars:

- A C clef read tenor or alto only (`OWN_C_LINES`): Bach's Contrapunctus I in his clefs,
  the soprano a fifth low. Now on the line through its middle, the staff measured where the
  clef stands (`_staff_shift`), when the box is a whole clef's height (a half-seen one in a
  photo's shadow had read an alto clef as mezzo).
- A time change after a key change at a barline (`OWN_TIME_AFTER_KEY`): looked for 4
  spaces past the barline, behind three naturals and a flat; Alkan's cut time missed.
- A line broken in two, 4 open-score staves over the 2 of the keyboard reduction
  (`frame.TIE_LARGER`): the page's usual line size, sizes 4, 2 and 6 once each, was a tie.
- A tie leaving a line's end only from the staff's last note (`ties.LINE_END_VOICE`): now
  from its voice's last, another voice going on past it.
- An arc's end inside its head up to the middle (`ties.INTO_HEAD`): a PDF's tie.
- A bar's two clefs taken in any order (`OWN_CLEFS_IN_ORDER`): Chopin's left hand in treble
  after the beat, back in bass by the barline; the later one holds at the next bar.
- A line's key on a tie between its staves taken as the one with more signs (`OWN_KEEP_KEY`):
  a first note's G sharp after F and C sharps; now the key the line before had.

After: ours 1717 / 1750, scans 1689 / 1697; the 13 sets before +3 (old prints -2, OpenScore +5). What is left
is spread: unmarked sextuplets, a chord a sixteenth late, a few missed ties and accidentals.
Tools: `$S/tools/vs.py RUN_A RUN_B SET` (per piece), `kinds.py` (the bars lost, by kind),
`tiemask.py`, `keydbg.py`, `clefdbg.py`, `stacks.py` (S = /tmp/claude-1000/s/851646074963/scratchpad).

**Held-out set scored again** (own36 = fc119a9, same kept readings; what ships as before,
its code unchanged): ours / what ships

| subset | bars | ours (3798893) | ours (fc119a9) | ships |
|---|---|---|---|---|
| OpenScore clean | 650 | 600 | 600 | 584 |
| OpenScore scan | 617 | 556 | 556 | 492 |
| OpenScore photo (8 kept) | 267 | 243 | 243 | 216 |
| Mutopia clean | 995 | 680 | 810 | 828 |
| Mutopia scan | 1013 | 679 | 801 | 761 |
| Mutopia photo | 956 | 626 | 745 | 657 |
| all | 4498 | 3384 | **3755** | 3538 |

The piano gap found on the new development set was the held-out set's too. Ours is now
ahead overall (only clean Mutopia PDFs still -18). Flags as before: ours raise fewer (ours
catch far fewer of the wrong bars; precision higher). Making our reader the default is
the owner's call; flag recall is what to improve before it.

**Then (2026-12-19, small hours), the new set's remaining gap:**

- Two ties in a chain meet under the middle head, where a PDF draws them, and the mask
  joins them into one arc from the first note to the third, a slur over the second
  (`ties.CHAINED`: a joined arc making no tie tried as its pieces).
- The re-reader, taking a bar over, kept the reader's ties by its notes' places, and ours
  write none: the ties lost (`rebar.BY_TIME`: matched by time in the bar then).
- A whole rest of one voice, beside another's notes, in a bar shorter than a whole note,
  is that voice's bar rest (`rebar.VOICE_REST`); a bar rest standing left of every note
  starts with the first (`rebar.REST_FIRST`).
- Two voices a step apart: the one stemmed down is set a head to the right and starts
  with the other (`rebar.SECOND_BESIDE`; only that way round: a sixteenth up after a
  voice's eighth down, close, is later).
- The bar after a repeat sign, short (the second half's upbeat in a dance), is read as
  long as it is (`OWN_SECTION_PICKUP`); a repeat's way told by the notes of the whole line,
  not its staff's (`repeats.WHOLE_LINE`: dots behind the line's clef and key on an empty
  staff read as a repeat back).
- A clef after the line's key, before its first note, is the first bar's
  (`OWN_FIRST_BAR_CLEF`); a key changed in the line is placed by the clef then
  (`OWN_KEY_IN_CLEF`, Rimsky-Korsakov's five sharps after a clef change).
- A tie leaving the line from the head it starts by, not only the nearest in height
  (`ties.NEAREST_END`).
- A 3 read over notes may be no triplet's (`rebar.NOT_THREE`, a correction: a scan's
  fingering, Chopin's 3 under a 5).

Through the app: mu2 1717 -> 1767 of 1949 (what ships, current code: 1751), mu2s 1689 ->
1731 (1697); the 13 sets before 6521 -> 6548 of 7210 (what ships 6461, +2 from the
re-reader's changes: ships38 -> ships46, nothing lost). One bar lost, set 3's real03-06 bar
16: the line's last C natural tied over to the next line's C as printed, the answer a C
sharp struck.

**Held-out set, scored a last time** (f9f48bd, both routes at that code; scores only): ours
3767 / what ships 3540 of 4498 (OpenScore clean 602/585, scan 556/493, photo 243/216; Mutopia
clean 814/828, scan 804/761, photo 748/657). +12 for ours since fc119a9 against +50 on the
development set: most of this round's fixes were cases the held-out pieces have few of.
Clean Mutopia PDFs are still the one subset where what ships is ahead (-14).

### Every bar Audiveris gets right (2026-12-19, morning)

The owner's steer, again: ours should get at least every bar Audiveris gets right, by doing
what Audiveris does where ours is worse, not by small rules. So the method changed: list
every bar what ships has right and ours wrong, on every development set
(`ourworse.py OURS SHIPS`: 275 bars at o46/ships46, against 787 both have wrong), sort them
by cause, open a spread of each cause's bars on the page, and fix the cause once for
every piece. What each was, and the fix:

- **A tie a slur touches** (arioso, Tchaikovsky op. 37 no. 2): on a born-digital page our
  reader drew the PDF's curves into a mask and took arcs back out of it, where a tie and a
  slur that cross are one blob. The PDF's own curves, each whole, are the arcs now
  (`ties.PDF_CURVES`; `found.curves` from `pdfshapes`).
- **A tie from a head two voices share** (Alkan, arioso, Plaintes): of two heads of the tied
  pitch before the arc, the pair was chosen by height alone, both alike, so the first; the
  arc then jumped the second, and was a slur. Now by how far each head is off the arc's end
  along it too (`ties.NEAREST_PAIR`); and a copy of either end's head (another voice's) is no
  note between (`ties.OWN_HEAD`).
- **A tie that stops short on a scan** (Tchaikovsky op. 37 no. 2 and no. 8): the arc thins out
  before its note; reached up to two and a half spaces on (`ties.SHORT_END`).
- **Ties lost when the re-reader re-times a note** (Tchaikovsky op. 37 no. 2 bar 104): the
  re-reader kept the reader's ties by time in the bar, and a note it put right was at
  another time. Now the k-th note of its pitch on its staff, where both readings have as many
  (`rebar.BY_RANK`).
- **A flag given to two stems** (MuseScore set, set 3: a quarter or half read an eighth): a
  flag went to every stem whose end was near it, so an eighth's flag, stem up, also made the
  next note (stem down, its head by the flag) an eighth. Each flag now goes to the one stem
  it hangs off: its left edge at the stem, its top at an up stem's top or its foot at a
  down stem's foot (`rebar.ONE_STEM_A_FLAG`).
- **A 3 over a beam that crosses the staves** (Strauss, Bach's ricercare, Tchaikovsky op. 37
  no. 1, a minuet): each staff took the run of its own notes nearest the 3, often the wrong
  three (the ricercare's four 3s took overlapping runs and the bar fell apart). Now a number
  over a beamed group goes to that group, on whichever staves its notes stand, with a rest
  beside it where the bracket takes one; a number left with no notes takes its staff's run
  as before (`rebar.BEAM_TUPLETS`, `TUPLET_RESTS`); only the part nearest it (a 3 under a
  voice's staff, over the piano's, is the piano's).
- **A PDF's 6 (and 2, 5, 7) never read**: only an italic 3 was taken from the PDF's text
  (`signs.ALL_TUPLET_DIGITS`: Handel's sextuplets).
- **A beamed run crossing between the hands** (Minuit, Rimsky-Korsakov op. 11 no. 3,
  Pilm): one voice across the staves, each staff's share written with the other's time left
  (`rebar.CROSS_BEAMS`); a half note sharing the beam's first stem (Minuit's bass under its
  arpeggios) is a half and the beam's note (`rebar.HALF_ON_BEAM`, born-digital pages, not
  where another staff's head stands on the line between: two stems one over the other).
- **A voice that pauses** (Rimsky-Korsakov op. 11 no. 1's middle voice under triplets): a
  voice may skip time where another voice of its staff sounds all through, stems its way, as
  printed in piano music, only where the voices do not chain otherwise (`rebar.PAUSES`).

- **A double whole note** (Rimsky-Korsakov): read, two wholes long (`rebar.BREVES`).
- **Quarters thrown out as grace notes in a bar of whole notes** (Rimsky-Korsakov): the small-
  head test took the bar's median head width, and a whole note's head is 1.4 times a quarter's.
  Each head is now measured against its own shape's printed width (`rebar.BY_SHAPE_WIDTH`).
- **Unmarked sextuplets passed between the hands** (Tchaikovsky op. 37 no. 1: a 16th rest, then
  five 16ths from the bass up into the treble, every beat): each beat's run across the staves,
  with the rest of its value that leads into it, chained into one voice (`rebar.CROSS_CHAINS`).
- **Tuplets must be whole** (`rebar.WHOLE_TUPLETS`): each run of a voice's tuplet notes starts and
  ends where a plain note could, or holds a whole group and passes on to another voice (a marked
  triplet, then the first note of the next, which the other hand finishes). This stops the
  "bar of triplets" guess making a lone quarter a triplet.
- **Pauses only as a last resort** (`rebar.PAUSES`): a voice may skip time only when no reading of
  the bar fits without it; tried inside every reading, it let straight sixteenths through.
- **Two notes of one beam never start together** (`rebar.BEAM_COLUMNS`): a stem down from the
  staff above and the next stem up from the one below put their heads within a space of each
  other (Tchaikovsky op. 37 no. 8, bars 50, 52, 179).
- **A dot after a second's pushed head** (`rebar.DOTS_PAST_SECOND`): the dots of a chord with a
  second stand after the pushed head; a note's dot out there is its own where its head is nearer.
- **A 16th after a dotted eighth over triplet eighths** (Strauss): the two stand 0.6 of a space
  apart, which the columns took as one time. Where nothing fits, the staves' notes that far
  apart are tried as two times (`rebar.SPLIT_COLUMNS`). Strauss song 45 -> 50 of 56 (ships 47).
- `ties.SHORT_END` is for scans only now: on a PDF the curve ends where it is drawn (it had made
  false ties in set 3 and Minuit).

Tried and dropped: a tie's end anywhere along a head it is under (Chopin +3, Tchaikovsky -6:
slurs from under a head became ties).

Measuring got faster too: `lanes.py` cuts each set into chunks of four pieces and keeps
seven lanes busy (a lane starts only with 2.5 GB free), both routes in one pass: about 25
minutes for all 15 sets, both routes, where it was over 45.

**Measured through the app (13 sets, 7210 bars; mu2 and mu2s, 1949 bars each):** o46 (state of
f9f48bd) ours 6548, ships 6461. o50 +6, o52 +25, o53 +9, o55 +9 (its four losses since fixed):
ours about 6597 against ships about 6460; mu2 1789 against 1754, mu2s 1755 against 1705 (o55).
Ships-right-ours-wrong bars: 275 at o46, 213 at o53. **Not yet measured on all sets**: the
switches from BREVES on in the list above (own56 to own59); each was checked on its bars and on
whole pieces (Tchaikovsky op. 37 no. 1: 74 -> 79 of 103, ships 75; Strauss 45 -> 50 of 56, ships
47; Minuit back to 21 of 32, ships 18), and the reader, rebar and signs tests pass. The next step is
a full two-route run (`lanes.py`) on this commit, then the remaining list: Minuit's bars 20, 24,
25, 28 (scans, loose), the allemande, Chopin op. 28 no. 22, the scans' ties.

**A per-bar fallback, measured, not built** (`hybridest.py`): ours, with what ships taken
for each bar ours flags itself (531 of 11108 bars), would read 10158 bars right, against
10058 ours alone and 9920 what ships (o50/ships50), the best of the three on 11 of 15 sets.
It needs Audiveris run beside ours (what ships runs now), so it is the owner's call.

### Every bar Audiveris gets right, continued (2026-12-20)

The full run on 9d1d831 (o60) put ours ahead of ships on every development set, and lost
some bars on the way. Each lost bar was opened on its page and traced to a cause. Each cause
was fixed once for every piece. Then the next cause on the list of bars ships reads right and
ours wrong was taken up.

- **A hollow head on a beam is black** (`rebar.BEAM_WINS`, scans only): the scan shows a head
  hollow, on a stem that a shared beam reaches. That note was read as a half note with its
  beams dropped, so the run's first note never rejoined its group. Now the beam decides, as in
  Audiveris: the head is black, and as long as its beams make it. Minuit on the scans: 13 -> 20
  of 32 (ships 17).
- **A bar closing a repeat, short by the upbeat** (the allemande, bar 9): the reader took a
  pickup at a forward repeat, but not the bar that closes the repeat, which is short by as
  much. Three switches, all needed (allemande 18 -> 20 of 20):
  - A closing bar that does not add up is read at the meter less the upbeat (`OWN_CLOSING` in
    `reader/page.py`).
  - fixup marks it short only where a bar across the repeat sign makes up the rest
    (`MUSICPDF_SHORT_HALVES`).
  - The re-reader keeps that mark (`rebar.SHORT_BARS`).
- **`:||:` drawn as one wide stroke** (Bach BWV 1006a, simulated scan): the thick and thin lines
  merged into a stroke 1.67 spaces wide, over the 1.5-space cap, and the barline was lost. A
  stroke 1.5 to 3 spaces wide is now split into its full-height column runs (`OWN_WIDE_BARS` in
  `reader/frame.py`). Result: 34 bars, as ships, with the repeats written.
- **Tuplets on another voice's grid** (`rebar.GRID_TUPLETS`; Rimsky-Korsakov op. 11 no. 1 had
  lost 55 bars at o60): WHOLE_TUPLETS threw out a triplet quarter that starts on the middle head
  of a beamed triplet in another voice.
  - A run may now start on another voice's tuplet note.
  - It may also start where another voice's last note ends, that voice's beam going no
    further: the figure handed over (Tchaikovsky op. 37 no. 1, bar 44).
  - It may end where another run starts, or inside one.
  - It may not start in another voice's gap (Strauss, bar 2: a 16th after a dotted eighth,
    over triplets).

  Rimsky op. 11 no. 1: 82 -> 93 of 94.
- **A bar of triplets with its beat rests plain** (`rebar.BEAT_RESTS`, cost 1.3): the "bar of
  triplets" guess made Rimsky's quarter rest a triplet rest. A variant now leaves rests of a beat
  or more plain. It costs more, so it reads only bars that nothing else reads.
- **A beam is added only where a beam-mate has it** (`rebar.BEAM_MATES`): "beam added" made
  32nds of bars 24 and 32 in Rimsky-Korsakov op. 11 no. 3, where "dot dropped" was the right
  fix.
  - On a printed page, a beamed note is never given a beam that no note of its beam has.
  - A scan can lose a beam along a whole group (pol009 bar 14, pol018 bar 20). There the
    correction costs 0.8 more, above "dot dropped" and past the 0.25 tie margin.
- **A chord split between the hands is not a passing run** (`rebar.CROSS_PASSING_ONLY`):
  CROSS_CHAINS chained Chopin op. 28 no. 17's split chords into one voice (bars 4, 12 and 36 on
  the simulated scans).
- **Two beams merged into one run** (`rebar.BEAM_HEIGHTS`, old prints): a scan joins two beams and
  the gap between them into one run, and that run counted as one beam (pol000).
  - Runs are now counted by height against the page's single beam: the commonest run height,
    where that is a plausible beam thickness.
  - Each count also has a floor in spaces: two beams with their gap stand at least 1.1 spaces
    high, three at least 1.9, four at least 2.7.
  - Without the floor, a slanted single beam counted as two: 4 bars lost on the owner's song
    and 4 on pol014.
- **A dot past a second, a step off only** (`DOTS_PAST_SECOND`): a unison of a black and a hollow
  head side by side took the other note's dot (menuet II, bar 9).
  - Tried: counting a head to the right as a second only if it is the higher note. But two
    voices a second apart put the upper voice on the left, stem up, so Tchaikovsky op. 37
    no. 8 lost 3 bars on each set. Dropped.
  - pol014 bar 21 stays wrong: a cramped print's next note, a step down and to the right,
    looks exactly like such a second.
- **Columns split only on a printed page** (`SPLIT_COLUMNS`): on a scan, notes 0.6 of a space
  apart are not the engraver's spacing (pol018 bar 16).
- **A PDF tie stops short only before accidentals** (`ties.SHORT_END`): on a PDF a curve ends
  where it is drawn, except where the next chord's accidentals stand in its way. Chopin op. 28
  no. 22 bar 12 is back, and set 3's two false ties stay away. On a scan, an arc with a head
  within a space of its end reached that head, so it is a slur, not a short tie.

- **A column by its last note too** (`rebar.NEAR_COLUMNS`): a column took a note only within a
  space of its first one. Where a voice's note is pushed left of a chord (the owner's song 2,
  bar 18: a lower voice's quarter beside the upper voice's eighth chord), the other staff's
  note under the chord, a pixel from it, fell out of the column and was timed a step later.
  The bar never read plain, and the guess it took instead replaced Audiveris's right bar on
  the shipped route. Now a note within half a space of a column's last note is in that
  column too: the song reads 38 -> 40 of 41 (bars 7 and 18), on the shipped route 36 -> 37.

- **A note tied on once, and into once** (`ties.ONCE`): of the 40 bars ships has right and ours
  wrong by an extra note, most were a tie missed and the note struck again. One cause: two
  short ties stacked between two chords (Rameau's Sauvages, bars 16, 48, 80). Each arc took the
  pair of heads nearest it, both the upper notes, so the second arc tied those again and the
  lower notes were struck again. A pair already tied is no longer a candidate, so the second
  arc takes the next pair. Sauvages +3, Rachmaninov's prelude op. 23 no. 10 +3.
- **A tie broken at a barline** (`ties.BAR_HANG`, scans mostly): a scan's tie that crosses a
  barline, over a time signature there, came out of the mask in pieces with nothing whole from
  note to note (Alkan op. 31 no. 2, bars 72 and 74). A piece that leaves its voice's last note,
  runs past the bar's other notes on the staff and ends at nothing goes on to that pitch at the
  next bar's first time, a few spaces on, as a tie hanging at a line's end goes to the next
  line's start.
- **A note between two lines goes to the staff its ledger lines lead to** (`rebar.LEDGERS_ACROSS`):
  a voice line's staff and the piano's below it were framed as two lines, and a high note on
  four ledger lines over the piano staff, midway between, was 3 px nearer the voice's staff. The
  voice took it too, so the note was written twice (the same bar wrong in all five photos of
  one song). The ledger rule already settled this between two staves of one line; it now also
  does between lines.

Measured on every set against round 55 (commit 9d1d831), bars right of 11108:

| set | ours, 55 | ours, now | ships, 55 | ships, now |
|---|---|---|---|---|
| Mutopia scans (mu2s) | 1755 | 1784 | 1705 | 1712 |
| Mutopia PDFs (mu2) | 1789 | 1813 | 1754 | 1757 |
| iPhone photos 1 | 1322 | 1329 | 1270 | 1271 |
| iPhone photos 2 | 1291 | 1298 | 1269 | 1270 |
| set 3 (PDFs) | 959 | 962 | 969 | 969 |
| MuseScore PDFs | 712 | 714 | 710 | 710 |
| old prints | 314 | 321 | 268 | 274 |
| Mutopia PDFs (mut5) | 437 | 461 | 426 | 431 |
| Mutopia scans (devmu) | 420 | 450 | 407 | 424 |
| OpenScore PDFs | 445 | 451 | 443 | 444 |
| OpenScore scans | 390 | 390 | 397 | 397 |
| real photos | 112 | 112 | 105 | 105 |
| real scans | 107 | 108 | 109 | 109 |
| the owner's song 2 | 38 | 40 | 37 | 37 |
| the owner's song 1 | 50 | 50 | 50 | 50 |
| **all** | **10141** | **10283** | **9919** | **9960** |

No set is lower on either route. One piece is: contrapunctusI on the ships route, scanned, -1.
Bars the ships route has right and ours wrong went from 213 (round 53) to 140 (round 67) to
116. Of those, 40 are the same notes at other times, spread over many pieces with no shared
cause; 24 are an extra note, most a tie still missed (a tie between two chords with a second
in them is shorter on a scan than the 0.7 of a space an arc must be: 0.55 wins one bar of 14
pieces and loses none, too little to change it); 20 are several things at once.

Tried and dropped: weighing dots by where each head's dot would sit (lost 2 bars of op. 37
no. 8), and making the right-hand head of a second the higher one for its dot (in two voices
the upper voice's head sits left: lost 3).

### A bar's timing as one search (2026-12-21)

The owner asked for bigger changes that make the code simpler instead of more rules. The
timing of a bar was a pile of tries in a fixed order: columns joined in combinations (none,
then one, two, three), then a born-digital page's staves split apart, then each misreading
alone, then two at a time, then all of it again with voices let pause, and `read_bar` reading
the bar up to five times (as printed, faint heads, guesses, faint heads and guesses, loose).
Each try had its own switch.

Now `rebar._assemble` is one search per bar. The events stand in columns (`_columns`), read
left to right. A column starts when the first note still sounding ends, or with the column
before it where it is printed beside it (`_side_by_side`: a second 0.2, a rest beside the
other voice 0.25, a head pushed aside 0.3), or (born-digital) as its staves' notes apart
(0.35). Each event is read as printed or misread at a cost (`_misread`, the costs measured
before). The bar's unmarked triplets are whole-bar readings (`_triplet_readings`). The
cheapest 48 partial readings are kept at each column. Two are kept for each set of times
still sounding and voices so far; without the voices in that key, valid paths were lost.
Every finished reading is checked once (`_holds`: the old voice rules, unchanged). The pick
goes as printed first, then a misreading the page shows, then a guess, with voices that pause
last; within each, the cheapest. As before, a misreading with a rival as cheap that times the
bar otherwise is no reading. `read_bar` reads once: again with faint heads only where nothing
holds without a guess, then loose.

Lessons:
- Putting voices inside the search exploded the states.
- Free time skips let it bend timings to fill voices. The old rule (start at the first end)
  is kept.
- Coverage must be the old end-to-start chain, not a union of spans.
- The as-printed search needs the full width: 8 kept lost Rimsky-Korsakov op. 11-2 bar 93.

Measured offline first, replaying every bar's recorded reading calls (corpus of 15 sets).
Each part was switched off in turn. The table gives the bars lost, our route / Audiveris's
(a negative number is a gain; the full run's count where it differed):

| part | ours | ships |
|---|---|---|
| second joined to its column | 203 | 48 |
| rest beside the other voice | 19 | 7 |
| head pushed aside | 12 | 3 |
| staves apart (born-digital) | 4 | 0 |
| voices that pause | 22 | 0 |
| a line crossing between the hands | 10 | 0 |
| a hand handing over | 0 | 1 |
| a bar rest counted from the start | 3 | 8 |
| a second beside, its head against the other | 6 | 0 |
| misread: dot dropped | 10 | 1 |
| misread: half note filled | 2 | 0 |
| misread: black head read hollow | 5 | 2 |
| misread: beam added | 18 | 0 |
| triplets: runs of threes | 25 | 0 |
| triplets: bar of triplets | 2 | 0 |
| triplets: simile | 16 | 1 |
| triplets: a 3 that is no triplet's | 9 | 0 |
| two misreadings as likely: none taken | -1 | 1 |
| as printed before misreadings (tiers) | -1 | 0 |
| misread: dot added (faint dot) | 0 | 0 (full run: 1) |
| misread: second dot dropped | 0 | 0 |
| a dot on the shorter note | 0 | 0 |
| triplets: bar of triplets, beat rests plain | 0 | 0 (full run: 1) |
| cost: a beam's notes in two voices | 0 | 0 (full run: 1) |
| costs: third voice, staff the other hand sounds, pausing | 0 each | 0 each |
| one stage instead of three | 0 | 0 |

With all of it, offline: +5 bars on each route, none lost. The full run (all 15 sets,
11,108 bars, the final code) gives ours 10283 -> 10287 and what ships 9960 -> 9965.
Gained on both routes: Chopin 28-17 bar 74, Rimsky-Korsakov op. 11-2 bars 11, 19, 75, 83
(scans). Lost on ours: Chopin 28-22 bar 39 (below).

Flags are as before. Ours: 25% of wrong bars caught, 52% of flags right, 2% of right bars
flagged; what ships: 52%, 45%, 7%. Speed is as before. CPU time on the old prints: ours
283.1 -> 282.8 s, what ships 440.0 -> 434.5 s. The assembly replayed alone is about 3.5
times faster, too small a share of a page's time to show.

The parts worth nothing offline came out together, and the full run (all 15 sets, both
routes) took back three of them. The offline replay cannot see two of the pipeline's paths.
Where a bar does not read, `read_bar` tries again with the faint heads, and fixup reads
each hand alone. A part that makes a bar readable at all, once taken out, sends that bar
down those paths, where it can be read wrong. Each of these three lost a bar on Audiveris's
route, Audiveris's right bar replaced by a wrong reading:
- the faint dot (old prints pol000 bar 16);
- the bar of triplets with its beat rests plain (Rimsky-Korsakov op. 11-1 bar 1);
- a beam's notes in two voices (op. 11-2 bar 83, its right hand read alone).

They stay. Out for good, the full run changing no bar: the second dot dropped, the dot on
the shorter note (and `Event.shared_dots`), and the costs of a third voice, of a staff the
other hand sounds, and of pausing voices. Pausing is still a last resort by rank. The 0.1
for a voice starting late or ending early is needed once those are gone: without it Bach's
ricercare bar 147 is lost. The tiers and the stages cost nothing either way. They stay: as
printed first is the rule a reader should follow, and the stages spare most bars the
misreadings' search. One misreading at most in a bar (not two the page shows) was tried
too: no bar won or lost by the judge. It drops readings like a last bar's two half notes
(one each hand) read filled, so it was left.

The proxy judge cannot see durations. One bar it called unchanged was lost in the full run:
Chopin 28-22 bar 39 (scan). Both readings put every note at its right time. The old dropped
the left hand's printed dot; the new reads the right hand's quarter chord as an eighth (a
beam added, 1.6, against a dot dropped and a line crossing between the hands). Both are
wrong. In the print the chord's lowest head is shared: a second stem runs down from it,
beamed to the F-sharp, an eighth pair under the held chord. The detector sees one stem (up),
so the F-sharp's beam has no mate and no reading of the events alone is right. The chord's
tie then stops short, and the MIDI judge hears the tied E-flat struck again.

Gone: `_timed`, `_try`, `_split_columns`, `_explain`, `_corrections`, `_drop_a_dot`,
`_fill_a_half`, `_undo_threes`, and every environment switch in rebar.py (74). Each switch is
now read the way it was on.

### Done (2026-12-18): steps 1 and 2

The search (`rebar._corrections`, `rebar._explain`, `MUSICPDF_SEARCH`) tries what the page
shows first, then faint heads, then guesses. A guess that makes the bar add up would
otherwise hide the faint head that really does (the owner's song bar 48). Pairs are tried
only where both corrections are backed by the page. Each correction's cost was set from
`$S/tools/calib.py`: how often a bar read with it is right, against the reader's own
reading of the same bars (all sets, every bar re-read):

| correction | bars | ours right | reader right |
|---|---|---|---|
| none, read differently | 469 | 79% | 21% |
| runs of triplets (no 3 printed) | 41 | 71% | 27% |
| a whole bar in triplets | 47 | 77% | 68% |
| a beam not seen | 61 | 72% | 62% |
| a black head read hollow (its beams kept) | 20 | 80% | 45% |
| a half note filled in | 14 | 43% | 36% |
| a dot not seen, none half seen | 13 | 54% | 38% (dropped: the owner's Shenandoah bar 18) |
| a beam made up | 13 | 8% | 8% (dropped) |
| any pair with a guess | 7 | 14% | 71% (dropped) |

Also new: an eighth's flag pushes its dot right, so the dot is measured from the flag
(`DOT_PAST_FLAG`: Minuit, chrétiens). A hollow head's beams are kept aside for the
black-head correction (`hollow_beams`).

### Measuring

`flags.py run` on kept readings with `MUSICPDF_REBAR=0`, `doubt` and `all` (`$S/exp/flags_mode.sh TAG MODE
SET...`); `compare.py` for bars won and lost; `ownvs.py` for the per-bar comparison; `why.py`
for each give-up's reason. The held-out set is scored only at each step's end.

## A PDF drawing reader

The vector-path parsing written for labels can also read PDFs made by notation
programs directly. That is a bonus for such PDFs, not the plan: the detector has to be
good on any page.
