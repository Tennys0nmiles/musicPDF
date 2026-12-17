# musicPDF

Put in a sheet-music PDF (or photos of the pages) and choose what to make from it:

- **Transpose**: a newly engraved PDF in another key (with chord symbols and
  lyrics), plus a MusicXML file you can edit in any notation app. Pick the key,
  or a number of semitones.
- **Practice tracks**: plain-piano recordings (WAV) of the whole piece or just its main line
  (the vocal or solo part), at any speed.
- or **both**: the tracks are then in the new key.

When a run is done, **Review & edit** shows each page of the original beside the
new score, so you can check one against the other and correct what was misread (notes,
lengths, lyrics, the title); a line-by-line check verifies the transposition note by note
(see [Checking the result](#checking-the-result)). **Save** keeps a score, edits and all,
under **Saved**, to print, copy or open again (see [Saved scores](#saved-scores)).
It runs on Windows, macOS and Linux, and from a phone through your computer
(see [On your phone](#on-your-phone)).

```
./musicpdf.py song.pdf --key Am --direction down    # -> song_-7.pdf, song_-7.musicxml
./musicpdf.py song.pdf --semitones 3                # -> song_+3.pdf
./musicpdf.py song.pdf --track both --speed 80      # -> song_full_80pct.wav, song_main_80pct.wav
./musicpdf.py song.pdf --key Bb --track main        # transposed PDF + its main-line track
./musicpdf.py song.pdf --semitones 2 --audit        # + song_+2_review.html and song_+2_audit.html, to check it
./musicpdf.py page.jpg --key F                      # a photo of one page works too
./musicpdf.py --serve                               # web page at http://localhost:8771
./musicpdf.py --app                                 # the same page, opened in your browser
```

On Windows use `.venv\Scripts\python.exe musicpdf.py ...`, or just the musicPDF
shortcut.

## Transposing

`--key` takes a key name: `Am`, `Bb`, `F# major`, `E♭ minor`. Relative major and
minor keys share a key signature, so `Am` and `C` give the same result; the web
page lists keys as pairs ("C major / A minor"). `--direction` picks whether the
music moves `up`, `down`, or whichever is `closest` (default). Or give
`--semitones N` (-12..12) instead. The new key is spelled with the fewest sharps
or flats.

Scale and exercise sheets work too: key names written on the page ("G Major",
"A harmonic minor", "C Major (B♭ Concert)", "Key of B♭") are renamed to match the
new key signatures, and each line keeps its own key.

## Practice tracks

The score is played back as plain piano (`--track full|main|both`):

- **whole piece** (`full`): every part, voice and accompaniment, on piano;
- **main line** (`main`): only the solo line above the accompaniment (a song's
  vocal line, a violin over piano); for a single-part score, the top notes of the
  upper staff.

`--speed` sets the tempo in percent (e.g. 75 to practice slower). Tempo marks
read from the page ("♩. = 80") and repeat counts ("Play 3 times") are honored;
chord symbols are not played. On the web page, the result also has buttons to
make more tracks at other speeds, with a player.

## Setup

### Windows 10 / 11

1. On the GitHub page, click **Code → Download ZIP**, and unzip it somewhere it can
   stay (e.g. `Documents\musicPDF`).
2. Double-click **`setup.bat`**. If Windows warns "Windows protected your PC", click
   *More info → Run anyway*. It downloads about 450 MB and takes a few minutes; no
   admin rights are needed and nothing is installed system-wide.
3. Open **musicPDF** from the new Desktop or Start-menu shortcut.

### macOS (Apple silicon or Intel)

1. On the GitHub page, click **Code → Download ZIP**; the Downloads folder unzips it.
   Move the folder somewhere it can stay (e.g. your home folder).
2. Double-click **`setup.command`**. If macOS says it can't be opened because it is
   from an unidentified developer, open **Terminal** instead, type `bash ` (with a
   space), drag `setup.sh` from the folder into the Terminal window, and press Return.
   It downloads about 450 MB (Python included) and takes a few minutes; no admin
   rights are needed.
3. Open **musicPDF** from Launchpad or Spotlight (setup puts it in your
   Applications folder).

### Linux (x86_64)

Tested on Ubuntu 24.04 (Python 3.10 or newer). Needs `python3` (with venv), `curl`,
and `unzip` (`sudo apt install python3-venv curl unzip`).

```
git clone https://github.com/Tennys0nmiles/musicPDF.git
cd musicPDF
./setup.sh
```

Then open **musicPDF** from the applications menu, or use the command line above. No
display is needed for the command line: it runs over ssh or on a server too.
(`setup.sh` is also the macOS setup; `setup.command` just runs it from Finder.)

### The app

The musicPDF shortcut opens the page in your web browser (it runs on your own
computer; nothing is uploaded anywhere). It quits by itself a few minutes after
the page is closed. The same from a terminal: `./musicpdf.py --app`. A log of the
last session is kept in `musicpdf.log`.

### On your phone

Your phone can use musicPDF through your computer, over your home Wi-Fi: the
computer does the reading and engraving (the tools are far too big for a phone),
the phone just shows the page. At the bottom of the page on the computer, under
**Use it from your phone**, click **Turn on** and scan the QR code with the phone's
camera. Then add it to the home screen (iPhone: *Share → Add to Home Screen*;
Android: *⋮ → Add to Home screen*) and it opens like an app. On the phone you can
pick a PDF from Files, or photograph the pages one after another (**Choose files →
Take Photo**; flat, straight on, evenly lit). Each photo, taken or chosen, is added as
the next page: the pages show as numbered tiles, to put in order or remove before **Go**.
On a computer, files can also be dropped onto the page.

- musicPDF must be open on the computer, and both must be on the same network.
- The link holds a secret key; other devices on the network get nothing without it.
  **Turn off** makes the old link stop working (the next **Turn on** makes a new one).
- The first time, the computer may ask whether to let Python (or musicPDF) accept
  network connections: allow it for private networks.
- The phone link uses port 8772 and stays the same between sessions, so the home-screen
  icon keeps working, unless the computer's address on the network changes; then scan
  the new code.

### What setup installs

The setup scripts download the programs this tool drives into `vendor/` (nothing
is installed system-wide; delete the folder to remove everything, plus the
shortcuts) and make a Python environment:

| Tool | Used for | License |
| --- | --- | --- |
| [musicPDF-omr](https://github.com/Tennys0nmiles/musicPDF-omr): our own copy of [Audiveris](https://github.com/Audiveris/audiveris) 5.11 | reading notes off the page (OMR) | AGPL-3.0 |
| [Tesseract](https://github.com/tesseract-ocr/tesseract)'s English model | used by the music reader for titles and lyrics | Apache-2.0 |
| [uv](https://github.com/astral-sh/uv) (Windows, macOS) | fetching Python | MIT/Apache-2.0 |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) (Python package) | running the symbol detector (optional: without it scans are read as before) | MIT |

One data file comes with the code: `words.txt.gz`, the [SCOWL](http://wordlist.aspell.net/)
American English word list (by Kevin Atkinson, permissive license in `WORDS-LICENSE.txt`),
used to correct words read from the page the same way on every system.

To check an installation: `.venv/bin/python tests/smoke.py` (Windows:
`.venv\Scripts\python.exe tests\smoke.py`) engraves a small test sheet, reads it
back (every note must come back right), transposes it, makes a practice track and the
before/after check. GitHub Actions runs it after every change on fresh Windows, macOS
and Ubuntu machines, installing from scratch with the setup scripts.

### Our own music reader

[musicPDF-omr](https://github.com/Tennys0nmiles/musicPDF-omr) is our copy (fork) of
Audiveris, the open-source music recognition program by Hervé Bitteur and its
contributors. We build its installers ourselves and change it as musicPDF needs; every
change is listed, with its date, in that repository's `CHANGES-musicPDF.md`. Like
Audiveris it is free software under the AGPL-3.0, with all its source public. (The
code still calls it "Audiveris" in places, as do its program files.)

`reader/` is the start of a music reader written from scratch in Python: so far it finds
staves, systems, barlines and measures (`tests/reader.py`). It isn't used for reading yet.

### Our own symbol detector

`detector.py` runs `detector.onnx` (14 MB), a small neural network (3.5 million weights)
that marks where every musical sign stands on a page image: noteheads, clefs, sharps and
flats, rests, dots, time and key signatures (83 kinds). It was trained by `dev/detector/`
on about 13,000 pages engraved from free scores (OpenScore Lieder, PDMX), each with the
exact place of each sign, the pictures roughened like scans and photos.

A PDF made by a notation program draws its signs as font glyphs, which musicPDF reads
exactly (`pdftext.py`). A scan or a photo has none; there the detector supplies them, and
the same checks run on its signs: clefs, keys and times as printed, each note's sharp or
flat, dots, rests, and notes of a chord the reader dropped put back. A sign is used only
where the detector is sure of it (score 0.5 and up). It takes a few seconds a page.
`tests/detector.py` checks it on an engraved page.

### Our own text reader

`ocr.py` reads chord names, lyrics and 8va labels. It is a small neural network
(`ocr_model.npz`, 1 MB) trained by `dev/train_ocr.py` on letters drawn in about 60
free typefaces (the ones a Linux machine has), blurred and thickened like print.
Callers that know what to expect pick the likeliest reading that is a chord symbol or
a dictionary word. To retrain: `.venv/bin/python dev/train_ocr.py` (about a minute).

## How it works

1. **Clean the page** (`clean.py`). Guitar chord diagrams are erased before
   recognition: Audiveris reads their "3fr" labels as triplets and they get in
   the way of the chord names.
2. **Recognize the music** (`omr.py`). Audiveris turns the page images into
   MusicXML; its project file also gives every bar's position on the page.
   Indented lines don't split the piece into separate "movements" (scale books
   indent every exercise), and pages with colored or gray print (a purple title,
   a gray instrument name) are thresholded rather than dithered, so that text
   stays readable.
3. **Read chord symbols** (`chords.py`). Audiveris misses most chord names with
   sharps, flats or superscripts (F♯m/C♯, B♭7♭9, Cmaj⁷), so the strip above each
   vocal line is read separately with our own text reader (`ocr.py`):
   superscripts are enlarged, each name is read as printed and enlarged, only
   readings that are real chord symbols are taken (from each letter's runners-up and
   each way of cutting touching letters apart), and identical-looking names across the
   piece pool their readings. A PDF made by a notation program carries its chord names
   as text: there each name is taken from the PDF itself, exactly (with its flats and
   sharps, which MuseScore sets in its music font).
4. **Repair the MusicXML** (`fixup.py`, `signs.py`, `lyrics.py`, `octaves.py`):
   - clefs, keys, time signatures, accidentals and rests checked against the PDF,
     where it was made by a notation program whose music font follows SMuFL
     (MuseScore, Dorico, recent Finale) or by LilyPond (Mutopia's scores; its font's
     signs are named in the PDF): such a PDF names every sign at its place. A
     small clef change in mid-line, a key change, a key of five flats read as one, a
     6/8 in mid-line, a missed sharp, a 16th rest missed in a run of 16ths are put
     right, with the pitches read under the wrong clef or key; a bar where a time
     signature's digits were read as notes is flagged;
   - chord symbols restored;
   - an accidental touching its note, which Audiveris reads as an extra
     notehead (D♭ → a C+D chord), turned back into the accidental;
   - rhythm: quadruplets in 6/8, invented triplets (the "3" of "Play 3 times"),
     triplets whose "3" the engraver left off after the first few (beamed in threes
     or sixes, across the staves too, or a quarter and an eighth over triplet
     eighths), lost or extra dots, whole-bar rests — each applied only when it makes
     the bar add up exactly;
   - what those leave, searched (`rhythm.py`): a voice too long for its bar is read
     again every way a few likely changes allow (a run of notes made a triplet on
     the beat, a dot added or taken off), and a line the reader split into several
     voices is put back together in the order its notes stand on the page, at its
     length or half of it (a figure whose beams it lost: Fauré's left-hand eighths,
     beamed across from the other staff, read as quarters). Notes printed one above
     the other sound together, so each reading must agree with the voices that do
     add up; one is used only when it is the single best, a merged line only when
     every note it moves stands under such a note;
   - bars still in doubt timed again from the page (`columns.py`): notes further
     right sound later and notes lined up across the staves sound together, so
     the bar's notes are grouped into columns by where they stand and every timing
     a few likely changes allow (a length halved or doubled, a dot, a triplet, a
     rest the reader missed) is weighed against that and against the spacing
     (engravers give a longer time more room). A bar is re-timed only when the page
     says the reading is wrong (notes it puts at different times are lined up, or
     the spacing disagrees with it) and one timing is clearly best;
   - ties the reader took for slurs (a chord held over the barline) made ties again;
   - notes our reader saw but could not place in time (dense piano writing): it
     writes them where the page puts them, after the notes they follow or under
     the notes they stand under, and marks them; their bars are flagged, since the
     pitches are read but the rhythm is a guess;
   - octave (8va / "(8)") lines found on the page and applied to the notes
     under them;
   - lyrics: held-syllable lines vs hyphens told apart by height, junk removed
     (dashed lines read as text), words not in the dictionary re-read from the
     page ("mme" → "mine"), and words Audiveris missed recovered from the line;
     on a PDF with its own text (one made by a notation program, not a scan) every
     syllable and missed line is taken as the PDF prints it, in any alphabet
     (Russian, Greek, accents), and italic words read as lyrics ("dolce", "marc.")
     are made directions;
   - "dynamics" and tuplet numbers that are really letters of nearby text dropped,
     and text directions re-read;
   - key labels over the clef ("G Major") kept, and not read as chord symbols;
   - title, subtitle and byline picked from the page text (not fingerings,
     copyright lines or footers);
   - no time signature (common on scale sheets): bars are left at their written
     length, neither repaired nor flagged, and a "3" fingering is not a triplet.
5. **Transpose** (`transpose.py`, our own): every note moves by the interval,
   spelled in the new key (G major → A major moves each note one letter and two
   semitones, so F♯ becomes G♯); key signatures move around the circle of fifths,
   picking the one with the fewest sharps/flats; chord symbols (root and bass)
   move with them, and key names in the text are renamed (`keynames.py`).
6. **Engrave** (`engraver/`, our own): the score is laid out and drawn as a PDF
   with music symbols designed here and the standard PDF fonts, so nothing is
   embedded or borrowed. Notes are spaced by duration, lines (and pages, if they fit)
   break where the original's did, and the pages keep the original's proportions; chord symbols,
   lyrics (with hyphens and extenders), dynamics, slurs, ties, beams, tuplets,
   8va lines, repeats and endings are drawn. Where each line is one hand or one
   instrument with the others silent (hands-separately exercises), empty staves
   are hidden.
7. **Practice tracks** (`audio.py`, `synth.py`, our own): a playback copy of the
   score (every part, or only the main line) is transposed the same way and played
   on a synthesized piano: repeats and first/second endings, tempo marks, ties,
   grace notes, fermatas and dynamics are followed.

## Checking the result

**Review & edit** (`review.py`; `NAME_review.html` from `--audit`, without the editing) puts
each page of the original beside the new score. Pointing at a bar, or tapping it, lights it up on both
sides; bars the reader was unsure of are orange, and a button goes from one to the next.
*Same key as the original* shows the score as read, before transposing, which is easier to
compare note by note. The new score turns its pages where the original does if the music
fits; where it doesn't, lines belonging to another page are faded.

In the app, clicking a note (or rest) in the new score opens a small card at it
(`edit.py` makes the changes): a step up or down, sharp, flat or natural, an octave up or
down, its length and dot, a rest made a note and back, a note added above it to make a
chord or deleted (a deleted note becomes a rest, so the beat stays), and its lyric, with
its hyphens. The keyboard does the same: ↑ ↓ a step, Shift ↑ ↓ an octave, ← → the next
note along the staff, 2–7 the length (as in MuseScore: 5 a quarter), `.` the dot, Delete,
Esc. The card also says how many beats the note's voice fills of the bar's (red when they
don't add up). Clicking elsewhere in a bar says what is doubtful in it, how each voice adds
up, its words (*dolce*, *rit.*) to correct, and marks an orange bar as checked once it is
right. *Title & credits* edits the title, subtitle, composer and lyricist, and *Key*
changes the new key. A step up follows the original's key signature, and sharp, flat or
natural is set as the score on screen shows the note, in either key. Each change redraws
the new score in a second or two; *Undo* takes changes back one at a time. Larger changes:
download the MusicXML file and open it in a notation app.

### Saved scores

**Save** (after a run, or in Review & edit) keeps the score in a folder of its own, under
`Documents/musicPDF` (`MUSICPDF_LIBRARY` sets another place): its PDF and MusicXML, ready
to print or open anywhere, and what reopening it for review needs. The **Saved** tab lists
them, newest first, to open for review and more edits, print, download, copy (*Make a
copy*, say before trying another key) or delete. *Save a copy* in Review & edit keeps the
edited score under a new name and leaves the saved one as it was.

Two different things can go wrong, and the **line-by-line check** (`audit.py`;
`NAME_audit.html` from `--audit`) separates them:

- **Reading** the music off the page (optical music recognition) is never perfect.
  Only a person can be sure, so the page shows each line of the original with the
  same bars **as read** underneath: compare the two. Bars the reader was unsure
  of are marked orange there (and **printed in red** in the PDF).
- **Transposing** is checked automatically: every note, chord symbol and key
  signature of the score as read must appear in the transposed score in the same
  place, moved by exactly the chosen interval. The page says so at the top
  ("All 2392 notes, 136 chord symbols and 3 key signatures in 120 bars moved by
  exactly +2 semitones"), or names the bars where something didn't.
  Notes spelled differently than the interval implies (E♯ written as F) are listed
  too: same pitch, other name.

`tests/samples.py` runs a batch of sheets and writes an index of their check pages;
with `--roundtrip SCORE.musicxml` it also measures the reading itself, by engraving
a score, reading the PDF back, and comparing note by note with the original.
`dev/symbols.py SCORE.musicxml ...` goes a level deeper: for each kind of symbol our
engraver draws (rests, accidentals, clefs, noteheads...) it reports how many the reader
found and how sure it was of them; the engraver's symbols are shaped with it.

## Accuracy

Optical music recognition is not perfect, so check the output against the
original. Bars the reader was unsure of are **printed in red** and listed when
the run finishes: their rhythm doesn't add up, Audiveris itself had low
confidence in their noteheads, it split one line into more voices than a staff
holds, it saw noteheads it left out of the score, a staff has neither a note
nor a rest, no clef was read on the line, a staff on the page was not read
at all (the bars on either side of it are flagged), its rhythm was worked out
by the searches above rather than read, or (on a PDF made by a
notation program) a dot the PDF prints, or does not, disagrees with the reading:
such a bar can add up and still be wrong. Fix those in **Review & edit**,
or in the `.musicxml` file (it opens in any notation app, e.g. MuseScore, Dorico or
Finale), or use `--keep DIR` to get the repaired, untransposed `score.musicxml`
to edit.

Known weak spot: small cue-size notes far above the staff on many ledger lines
(e.g. a brass line written into the vocal staff) — Audiveris misreads them; they
are flagged red. Clean printed scores work best. Phone photos work too: uneven
light and shadows are evened out, the table around the page is cropped away,
and the page is straightened (turned level, its curl and bowed staff lines
flattened, a slant from shooting at an angle taken out). Sharp, well-lit photos
taken from above read best; handwriting won't.

The lyric spell-check uses the system word list (`/usr/share/dict/words`; on
Ubuntu `sudo apt install wamerican`); without one (and on Windows) that step is
skipped.

A full run takes roughly 20 seconds per page.
