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
   text, plus notes where we give up.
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
