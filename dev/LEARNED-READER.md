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
3. Our own assembly (`reader/`) works from detections: heads to stems, beams to
   rhythm, voices, with bar arithmetic as the judge. Audiveris becomes the fallback,
   then goes.

## Evaluation

- The held-out set is `/internal/sheets-test/heldout`: 20 OpenScore songs and 14
  Mutopia pieces, each clean, as a scan and as a photo. **Never debug on it, only
  score.** `run-baseline.sh` measures main at 7591147 with reader mp7.
- The development sets (the scratchpad and `/internal/sheets-test/harness`) are for
  finding and fixing problems.
- A change ships only if the held-out score rises and no development set falls.

## A PDF drawing reader

The vector-path parsing written for labels can also read PDFs made by notation
programs directly. That is a bonus for such PDFs, not the plan: the detector has to be
good on any page.
