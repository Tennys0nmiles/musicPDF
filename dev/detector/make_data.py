"""Training pages: many scores printed by MuseScore in many looks, each labelled by labels.py.

    python make_data.py OUT --mscore MSCORE [--lieder DIR] [--pdmx DIR] [--minutes M]
                        [--workers W] [--limit N]

--lieder: a clone of github.com/OpenScore/Lieder (CC0): songs for voice and piano.
--pdmx: a folder with PDMX.csv and mxl/ (zenodo.org/records/15571083, CC BY 4.0; the scores
themselves are public domain or CC0). Taken: scores for voice and piano, for piano, and a few
for other instruments, whose licence is not in doubt.

Every song is printed in a random music font, staff size and line weights. Written to OUT:
SOURCE-ID-N.npz (N: the look; the pages as labels.py makes them, compressed one by one). Songs come in a fixed random order, so a
run cut short by --minutes still has a mix; songs already there are skipped.

No test or held-out piece is used: those songs are left out of Lieder by their ids, and
every composer in the test sets is left out of PDMX altogether.
"""
import argparse, csv, os, random, re, shutil, subprocess, sys, tempfile, time, unicodedata, zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent)]

MAX_PAGES = 6   # per print, so that long scores don't crowd out the rest
FONTS = ["Leland", "Bravura", "Emmentaler", "Gonville", "MuseJazz", "Petaluma", "Finale Maestro", "Finale Broadway"]
WEIGHTS = [5, 5, 4, 3, 1, 1.5, 4, 1]   # the handwritten-looking ones are rarer in print
TEXT = ["Edwin", "FreeSerif", "FreeSans", "Campania"]
TUPLET = ["C059", "Nimbus Roman", "P052"]   # (labels.TUPLET_FACES: tuplet numbers only)

# The songs of /internal/sheets-test (development) and its held-out set, by OpenScore id
TEST_IDS = set("""5946872 6915685 6810863 6994338 5142672 5052714 5051724 4999332 6012947 7086632 6199572
5069028 5121692 5077660 5045654 5060924 7163829 6230258 6602016 6609555 6610246 6247458 6247913 6059127
6576011 5907870 6605890 5001997 6054943 4985935 5093803 6447758 4946077""".split())
# Composers of any piece in those sets (Mutopia's too)
TEST_COMPOSERS = set("""schubert schumann faure mendelssohn hensel wolf mahler chaminade debussy strauss brahms
beethoven chausson cornelius delius gabriel gonzaga kinkel lang lebeau beau paradis philp reichardt schroter
schroeter corona warlock heseltine chopin szopen alkan albeniz bach tchaikovsky tschaikowsky tchaikowsky
chaikovsky ries rimsky korsakov adam rameau stanchinsky petzold sor joplin satie""".split())
PIANO, VOICE = set(range(0, 8)), {52, 53, 54}


def plain(text: str) -> list[str]:
    """Words in lower case without accents."""
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z]+", t)


def lieder(root: Path) -> list[tuple[str, Path]]:
    out = []
    for p in sorted(root.glob("scores/**/lc*.mscx")):
        if p.stem[2:] not in TEST_IDS:
            out.append((f"lieder-{p.stem[2:]}", p))
    return out


def pdmx(root: Path, rng: random.Random) -> list[tuple[str, Path]]:
    """A mix from PDMX: songs with piano first, then piano music, then others."""
    sung, piano, other = [], [], []
    yes = lambda r, k: r[k] == "True"
    with open(root / "PDMX.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not (yes(r, "subset:no_license_conflict") and yes(r, "subset:all_valid")
                    and yes(r, "subset:deduplicated")) or yes(r, "is_draft"):
                continue
            try:
                programs = [int(t) for t in r["tracks"].split("-")]
                bars, density, lyrics = float(r["song_length.bars"]), float(r["notes_per_bar"]), int(r["n_lyrics"])
            except ValueError:
                continue
            if not 12 <= bars <= 250 or density < 3 or len(programs) > 5:
                continue
            words = plain(" ".join(r[k] for k in ("composer_name", "artist_name", "title", "song_name", "subtitle")))
            if TEST_COMPOSERS & set(words):
                continue
            path = root / r["mxl"]
            item = (f"pdmx-{path.stem[-12:]}", path)
            has_piano = any(p in PIANO for p in programs)
            if has_piano and all(p in PIANO | VOICE for p in programs) and (lyrics > 30 or VOICE & set(programs)):
                sung.append(item)
            elif all(p in PIANO for p in programs):
                (piano if density >= 7 else other).append(item)
            else:
                other.append(item)
    print(f"PDMX: {len(sung)} with voice and piano, {len(piano)} for piano, {len(other)} others", flush=True)
    for group in (sung, piano, other):
        rng.shuffle(group)
    return sung[:4000] + piano[:4000] + other[:1200]


def style(rng: random.Random) -> str:
    """A random look (MuseScore style file)."""
    font = rng.choices(FONTS, WEIGHTS)[0]
    u = rng.uniform
    tags = {"musicalSymbolFont": font, "musicalTextFont": "Leland Text",
            "Spatium": f"{u(1.35, 2.0):.3f}",
            "staffLineWidth": f"{u(0.07, 0.16):.3f}", "ledgerLineWidth": f"{u(0.1, 0.2):.3f}",
            "stemWidth": f"{u(0.08, 0.16):.3f}", "barWidth": f"{u(0.12, 0.24):.3f}",
            "beamWidth": f"{u(0.42, 0.56):.3f}",
            "slurMidWidth": f"{u(0.12, 0.26):.3f}", "tieMidWidth": f"{u(0.12, 0.26):.3f}",
            "minNoteDistance": f"{u(0.3, 0.8):.2f}",
            "lyricsOddFontFace": rng.choice(TEXT), "lyricsEvenFontFace": rng.choice(TEXT),
            "titleFontFace": rng.choice(TEXT), "expressionFontFace": rng.choice(TEXT),
            "tupletUseSymbols": int(rng.random() < 0.4), "tupletFontFace": rng.choice(TUPLET),
            "tupletFontStyle": rng.choice([0, 1, 2, 3])}   # plain, bold, italic, both
    body = "".join(f"<{k}>{v}</{k}>" for k, v in tags.items())
    return f'<?xml version="1.0" encoding="UTF-8"?><museScore version="4.40"><Style>{body}</Style></museScore>'


def make(name: str, src: str, look: int, out: str, mscore: str) -> tuple[str, int, str]:
    """One print of one score -> its .npz. Returns (name, pages, error)."""
    target = Path(out) / f"{name}-{look}.npz"
    if target.exists():
        return target.stem, 0, "there already"
    import numpy as np
    import labels
    rng = random.Random(f"{name}-{look}")
    home = Path(tempfile.gettempdir()) / f"mscore-{os.getpid()}"   # settings of its own: workers run side by side
    home.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="page-"))
    try:
        (work / "look.mss").write_text(style(rng))
        env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home), XDG_DATA_HOME=str(home),
                   XDG_CACHE_HOME=str(home), XDG_RUNTIME_DIR=str(home), QT_QPA_PLATFORM="offscreen",
                   MU_QT_QPA_PLATFORM="offscreen")   # (MuseScore reads its own variable)
        r = subprocess.run([mscore, "-S", str(work / "look.mss"), "-o", str(work / "p.pdf"), src], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=150)
        if not (work / "p.pdf").exists():
            return target.stem, 0, f"MuseScore made no PDF (exit code {r.returncode})"
        data = labels.score_labels(work / "p.pdf", MAX_PAGES, rng)
        if data is None:
            return target.stem, 0, "no page with music"
        n = int(data["pages"])
        packed = {"pages": data["pages"]}   # train.py's format: each page zlib-compressed by itself
        for i in range(n):
            packed[f"shape{i}"], packed[f"glyph{i}"] = np.array(data[f"img{i}"].shape), data[f"glyph{i}"]
            for what in ("img", "mask"):
                packed[f"z{what}{i}"] = np.frombuffer(zlib.compress(data[f"{what}{i}"].tobytes(), 6), np.uint8)
        tmp = target.with_suffix(".part")
        with open(tmp, "wb") as f:
            np.savez(f, **packed)
        os.replace(tmp, target)
        return target.stem, n, ""
    except Exception as e:
        return target.stem, 0, f"{type(e).__name__}: {e}"[:160]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--mscore", required=True)
    ap.add_argument("--lieder", type=Path)
    ap.add_argument("--pdmx", type=Path)
    ap.add_argument("--files", type=Path, nargs="*", default=[], help="scores to use besides (to try it out)")
    ap.add_argument("--minutes", type=float, default=75)
    ap.add_argument("--workers", type=int, default=len(os.sched_getaffinity(0)))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(5)
    jobs = [(f"file-{p.stem}", p, k) for p in a.files for k in range(2)]
    if a.lieder:
        songs = lieder(a.lieder)
        print(f"Lieder: {len(songs)} songs", flush=True)
        jobs += [(n, p, k) for n, p in songs for k in range(3)]
    if a.pdmx:
        jobs += [(n, p, 0) for n, p in pdmx(a.pdmx, rng) if p.exists()]
    rng.shuffle(jobs)
    if a.limit:
        jobs = jobs[:a.limit]
    t0, pages, done, errors = time.time(), 0, 0, {}
    print(f"{len(jobs)} prints to make, {a.workers} at a time, for at most {a.minutes:.0f} min", flush=True)
    with ProcessPoolExecutor(a.workers, max_tasks_per_child=40) as pool:
        waiting, queue = set(), iter(jobs)
        more = True
        while more or waiting:
            while more and len(waiting) < 2 * a.workers:
                job = next(queue, None)
                if job is None or time.time() - t0 > a.minutes * 60:
                    more = False
                    break
                waiting.add(pool.submit(make, job[0], str(job[1]), job[2], str(a.out), a.mscore))
            if not waiting:
                break
            f = next(as_completed(waiting))
            waiting.discard(f)
            name, n, err = f.result()
            done += 1
            pages += n
            if err:
                kind = re.sub(r"[\d.]+", "#", err)
                errors[kind] = errors.get(kind, 0) + 1
                if errors[kind] <= 3:
                    print(f"  {name}: {err}", flush=True)
            if done % 200 == 0:
                print(f"{time.strftime('%H:%M:%S')} {done} prints, {pages} pages, {(time.time() - t0) / 60:.0f} min", flush=True)
    print(f"made {pages} pages from {done} prints in {(time.time() - t0) / 60:.1f} min; failures: {errors}", flush=True)


if __name__ == "__main__":
    main()
