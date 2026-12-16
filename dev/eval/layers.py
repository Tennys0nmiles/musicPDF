"""layers.py LAYER KEEPDIR OUTDIR PDF=TRUTH...: gen/rescore.py with the repairs above LAYER off.
0 the reader alone; 1 + the early repairs (Oct 6 - Dec 8: figure rules, glued accidentals, 8va,
slurs to ties, doubled heads, courtesy slivers); 2 + the PDF's own signs (Dec 10); 3 + the voice
search (Dec 15); 4 + the column-time solver (Dec 15); 5 + shared ties (= everything)."""
import os, sys, runpy
sys.path.insert(0, os.environ['REPO'])
layer = int(sys.argv.pop(1))
import fixup, signs, octaves, rhythm, columns
none = lambda *a, **k: set()
if layer < 5:
    fixup._shared_ties = lambda *a, **k: None
if layer < 4:
    columns.solve = none
if layer < 3:
    rhythm.solve = none
if layer < 2:
    signs.fix = signs.fix_clefless = none
if layer < 1:
    for f in ('_double_heads', '_split_staves', '_repair_tuplets', '_implied_triplets', '_beat_triplets',
              '_stretched_lines', '_chain_voices', '_repair_rhythm', '_slurs_to_ties', '_drop_courtesy_slivers'):
        setattr(fixup, f, lambda *a, **k: None)
    fixup._thirds_wanted = lambda *a, **k: False
    fixup._fix_glued_accidentals = none
    octaves.apply = lambda *a, **k: 0
rescore = '/internal/sheets-test/kept/gen/rescore.py'
sys.argv = [rescore] + sys.argv[1:]
runpy.run_path(rescore, run_name='__main__')
