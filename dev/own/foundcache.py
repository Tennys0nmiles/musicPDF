"""Import to cache detector.page on disk (keyed by the page image's bytes): a reader run after the
first skips the network. FOUND_CACHE: the folder (default ~/.cache/musicpdf-found;
small: about 40 KB a page)."""
import gzip, hashlib, os, pickle
from pathlib import Path
import numpy as np
import detector

DIR = Path(os.environ.get('FOUND_CACHE', str(Path.home() / '.cache' / 'musicpdf-found')))
DIR.mkdir(parents=True, exist_ok=True)
_page = detector.page


def page(gray, space=None):
    key = hashlib.sha1(np.ascontiguousarray(gray).tobytes() + repr((gray.shape, space)).encode()).hexdigest()
    f = DIR / f'{key}.pkl.gz'
    if f.exists():
        d = pickle.loads(gzip.decompress(f.read_bytes()))
        masks = {k: np.unpackbits(v, count=n).reshape(shape).astype(bool) for k, (v, n, shape) in d['masks'].items()}
        return detector.Found(signs=d['signs'], space=d['space'], masks=masks, cell=d['cell'])
    got = _page(gray, space)
    if got is not None:
        masks = {k: (np.packbits(v.ravel()), v.size, v.shape) for k, v in got.masks.items()}
        tmp = f.with_suffix('.tmp')
        tmp.write_bytes(gzip.compress(pickle.dumps({'signs': got.signs, 'space': got.space, 'cell': got.cell, 'masks': masks}), 3))
        tmp.rename(f)
    return got


detector.page = page
