#!/usr/bin/env python3
"""Generation et verification des vecteurs PCM de reference (chantier C5,
spec AT2150A rev 0.2 section 7.3).

Usage : python3 tools/gen_ref_vectors.py [-v]

Genere dans vectors/ :
  - bypass_std.raw        bypass du programme standard, compare BIT A BIT au
                          modele YM2149 independant (tools/ym2149_ref.py,
                          ecrit depuis la spec 3.6) — demontre le bypass
                          bit-identique (spec 7.1), pas une comparaison du
                          code a lui-meme.
  - env_shape_00..15.raw  les 16 formes d'enveloppe, compareses bit a bit au
                          meme modele independant (table normative spec 3.6).
  - hp_r0/r1/r2.raw       HP avec resonances 0/1/2 (k = 2,000/1,3636/1,0345
                          non satures), valides contre un modele SVF TPT
                          flottant ecrit depuis la spec 5.5.
  - modeswitch_lp_hp.raw  bascule de MODE LP->HP a l'echantillon 20000 SANS
                          reset des integrateurs (spec 4.4), validee contre
                          le modele flottant a Etats continus.
  - extrema_cutoff0/127.raw, extrema_vol0/127.raw  extrema CUTOFF/VOLUME,
                          valides contre le modele flottant (vol=0 : silence).
  - MANIFEST.md           description de chaque vecteur, resultat, et
                          empreintes SHA256 des .raw (reference figee — les
                          .raw sont hors git, *.raw dans .gitignore).

Modes :
  python3 tools/gen_ref_vectors.py           regenere et re-verifie tout
  python3 tools/gen_ref_vectors.py --check   verifie les .raw presents contre
                                            les SHA256 du MANIFEST, SANS
                                            regenerer (cross-check FPGA, M3)

Code de sortie : 0 si tout passe, 1 sinon.
"""
import hashlib
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))

from ym2149_ref import render_std_program
from test_at2150_q30 import (run_config, clean_ansi, read_raw,
                             svf_reference, TOL_LSB)

VECT = ROOT / 'vectors'
SWITCH_AT = 20000

FAIL = []


def check(tag, cond, detail=''):
    print(f"[{'PASS' if cond else 'FAIL'}] {tag}" + (f'  ({detail})' if detail else ''))
    if not cond:
        FAIL.append(tag)
    return cond


def max_diff(a, b):
    return max((abs(x - y) for x, y in zip(a, b)), default=0) if len(a) == len(b) else float('inf')


def sha256_of(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_sha():
    """Verifie les vecteurs .raw presents contre les empreintes SHA256 du
    MANIFEST, SANS regenerer — usage : cross-check d'une implementation
    tierce (FPGA, jalon M3) contre la reference figee."""
    manifest = VECT / 'MANIFEST.md'
    if not manifest.exists():
        print('FAIL : vectors/MANIFEST.md absent')
        return 1
    rows = re.findall(r'^\| `([^`]+\.raw)` \| `([0-9a-f]{64})` \|$',
                      manifest.read_text(), re.M)
    if not rows:
        print('FAIL : aucune empreinte SHA256 trouvee dans MANIFEST.md')
        return 1
    bad = 0
    for fname, want in rows:
        p = VECT / fname
        if not p.exists():
            print(f'[FAIL] {fname} : absent')
            bad += 1
            continue
        got = sha256_of(p)
        ok = got == want
        print(f'[{"PASS" if ok else "FAIL"}] {fname} sha256 '
              + ('identique' if ok else f'DIFFERENT (MANIFEST {want}, fichier {got})'))
        if not ok:
            bad += 1
    print(f'{len(rows) - bad}/{len(rows)} empreintes conformes')
    return 1 if bad else 0


def svf_reference_switch(x_seq, cutoff, resonance, volume, switch_at):
    """Modele SVF flottant avec bascule de MODE LP->HP a switch_at, Etats
    CONTINUS (aucun reset d'integrateurs, spec 4.4)."""
    import math
    FS = 48000.0
    fc = 40.0 * (12000.0 / 40.0) ** (cutoff / 127.0)
    g = math.tan(math.pi * fc / FS)
    Q = 0.5 + 3.5 * (resonance / 15.0)
    k = 1.0 / Q
    a1 = 1.0 / (1.0 + g * (g + k))
    a2 = g * a1
    a3 = g * a2
    gain = volume / 64.0
    ic1 = ic2 = 0.0
    out = []
    for i, ym in enumerate(x_seq):
        x = ym / 65536.0
        v3 = x - ic2
        v1 = a1 * ic1 + a2 * v3
        v2 = ic2 + a2 * ic1 + a3 * v3
        ic1 = 2.0 * v1 - ic1
        ic2 = 2.0 * v2 - ic2
        y = v2 if i < switch_at else (x - k * v1 - v2)
        y *= gain
        v = math.floor(y * 65536.0)
        out.append(max(-32768, min(32767, v)))
    return out


def main():
    verbose = '-v' in sys.argv
    VECT.mkdir(exist_ok=True)

    commands = [
        'at2150 cap bypass 70 0 64 vectors/bypass_std.raw',
        'at2150 cap hp 70 0 64 vectors/hp_r0.raw',
        'at2150 cap hp 70 1 64 vectors/hp_r1.raw',
        'at2150 cap hp 70 2 64 vectors/hp_r2.raw',
    ]
    commands += [f'at2150 capshape {s} vectors/env_shape_{s:02d}.raw' for s in range(16)]
    commands += [
        f'at2150 capswitch 70 12 64 {SWITCH_AT} vectors/modeswitch_lp_hp.raw',
        'at2150 cap lp 0 12 64 vectors/extrema_cutoff0.raw',
        'at2150 cap lp 127 12 64 vectors/extrema_cutoff127.raw',
        'at2150 cap lp 70 12 0 vectors/extrema_vol0.raw',
        'at2150 cap lp 70 12 127 vectors/extrema_vol127.raw',
    ]

    def done(text):
        return text.count('Wrote ') >= len(commands)

    text = run_config(commands, wait_for=done, timeout=300.0)
    n_wrote = text.count('Wrote ')
    check('toutes les captures generees', n_wrote >= len(commands),
          f'{n_wrote}/{len(commands)}')

    results = []   # (fichier, description, verification) pour le MANIFEST

    # --- 1. bypass bit-identique vs modele YM2149 independant ---
    bypass = read_raw(str(VECT / 'bypass_std.raw'))
    ref = render_std_program(0x09)
    d = max_diff(bypass, ref)
    ok = check('bypass_std.raw bit-identique au modele YM2149 independant '
               '(spec 3.6)', len(bypass) == len(ref) and d == 0,
               f'n={len(bypass)}/{len(ref)} ecart_max={d}')
    results.append(('bypass_std.raw',
                    'Bypass du programme standard (4 notes + queue)',
                    f'bit-identique au modele independant ym2149_ref.py : {"OUI" if ok else "NON"} '
                    f'(ecart max {d} LSB)'))

    # --- 2. les 16 formes d'enveloppe, bit a bit vs modele independant ---
    shapes_ok = True
    for s in range(16):
        got = read_raw(str(VECT / f'env_shape_{s:02d}.raw'))
        want = render_std_program(s)
        d = max_diff(got, want)
        if len(got) != len(want) or d != 0:
            shapes_ok = False
            check(f'env_shape_{s:02d}.raw bit-identique au modele', False,
                  f'ecart_max={d}')
    check('les 16 formes d\'enveloppe bit-identiques au modele independant '
          '(table normative spec 3.6)', shapes_ok)
    results.append(('env_shape_00..15.raw',
                    'Les 16 formes d\'enveloppe (bypass)',
                    f'bit-identiques au modele independant : {"OUI" if shapes_ok else "NON"}'))

    # --- 3. HP resonances 0/1/2 + extrema + modeswitch vs modele SVF flottant ---
    x_seq = bypass
    filtered = [
        ('hp_r0.raw', 'hp', 70, 0, 64, 'HP res=0 (k=2,000 non sature)'),
        ('hp_r1.raw', 'hp', 70, 1, 64, 'HP res=1 (k=1,3636)'),
        ('hp_r2.raw', 'hp', 70, 2, 64, 'HP res=2 (k=1,0345)'),
        ('extrema_cutoff0.raw', 'lp', 0, 12, 64, 'CUTOFF=0 (40 Hz)'),
        ('extrema_cutoff127.raw', 'lp', 127, 12, 64, 'CUTOFF=127 (12 kHz)'),
        ('extrema_vol127.raw', 'lp', 70, 12, 127, 'VOLUME=127 (gain ~x1,98)'),
    ]
    for fname, mode, c, r, v, desc in filtered:
        got = read_raw(str(VECT / fname))
        want = svf_reference(x_seq, mode, c, r, v)
        d = max_diff(got, want)
        ok = check(f'{fname} ({desc}) conforme au modele SVF flottant',
                   d <= TOL_LSB, f'ecart_max={d} LSB')
        results.append((fname, desc,
                        f'conforme au modele SVF flottant (spec 5.5) a {d} LSB pres : '
                        f'{"OUI" if ok else "NON"}'))

    got = read_raw(str(VECT / 'extrema_vol0.raw'))
    ok = check('extrema_vol0.raw (VOLUME=0) : silence total',
               all(v == 0 for v in got), f'max={max(abs(v) for v in got)}')
    results.append(('extrema_vol0.raw', 'VOLUME=0 (silence)',
                    f'silence total : {"OUI" if ok else "NON"}'))

    got = read_raw(str(VECT / 'modeswitch_lp_hp.raw'))
    want = svf_reference_switch(x_seq, 70, 12, 64, SWITCH_AT)
    d = max_diff(got, want)
    ok = check(f'modeswitch_lp_hp.raw : bascule LP->HP a l\'echantillon {SWITCH_AT} '
               'SANS reset des integrateurs, conforme au modele a Etats continus',
               d <= TOL_LSB, f'ecart_max={d} LSB')
    results.append(('modeswitch_lp_hp.raw',
                    f'Transition de MODE LP->HP a l\'echantillon {SWITCH_AT} (spec 4.4)',
                    f'Etats continus verifies contre le modele flottant a {d} LSB pres : '
                    f'{"OUI" if ok else "NON"}'))

    # --- MANIFEST ---
    lines = [
        '# Vecteurs PCM de reference AT2150A (spec rev 0.2, section 7.3)',
        '',
        f'Generes le chantier C5 par `tools/gen_ref_vectors.py` (emulateur STonSynth,',
        'programme de notes standard : 4 notes 478/379/319/239 de 220 ms + queue',
        'de 250 ms, Fs = 48000 Hz, int16 mono little-endian, 54240 echantillons).',
        '',
        '## References utilisees (pas de comparaison du code a lui-meme)',
        '',
        '- **YM2149 (bypass, formes d\'enveloppe)** : modele Python independant',
        '  `tools/ym2149_ref.py`, ecrit depuis les formules normatives de la spec 3.6',
        '  (manuel Yamaha YM2149) + table de niveaux DAC hardware. Comparaison',
        '  **bit a bit** exigee.',
        '- **Filtre (HP/LP/extrema/transitions)** : modele SVF TPT flottant ecrit',
        '  depuis la spec 5.5 (`svf_reference` de `tools/test_at2150_q30.py`),',
        '  execute sur la sequence d\'entree extraite du bypass. Seuil PASS du',
        f'  test : {TOL_LSB} LSB int16 (quantification Q2.30) ; l\'ecart MESURE',
        '  est rapporte dans le tableau ci-dessous.',
        '- **Hatari** : ne permet pas de dump PCM deterministe headless (seulement',
        '  de l\'enregistrement AVI temps reel) ; la reference externe Hatari est',
        '  utilisee au niveau Registres (trace `--trace psg_write`) : cross-check',
        '  Hatari stock vs STonSynth sur le meme binaire MIDISYN v8 — ecritures YM',
        '  des notes identiques (voir `tools/test_midisyn_hatari.py`, 10/10).',
        '',
        '## Vecteurs',
        '',
        '| Fichier | Contenu | Verification |',
        '|---|---|---|',
    ]
    for fname, desc, verif in results:
        lines.append(f'| `{fname}` | {desc} | {verif} |')
    lines += [
        '',
        '## Empreintes SHA256 (reference figee)',
        '',
        'Les fichiers `.raw` sont exclus du suivi git (`*.raw` dans `.gitignore`,',
        'convention du repo) ; ils se regenerent deterministement par la commande',
        'ci-dessous. Les empreintes ci-apres figent la reference : toute',
        'regeneration — STonSynth ou future implementation FPGA (jalon M3) —',
        'doit produire des fichiers au hash identique. Verification SANS',
        'regenerer : `python3 tools/gen_ref_vectors.py --check`.',
        '',
        '| Fichier | SHA256 |',
        '|---|---|',
    ]
    for p in sorted(VECT.glob('*.raw')):
        lines.append(f'| `{p.name}` | `{sha256_of(p)}` |')
    lines += [
        '',
        '## Reproductibilite',
        '',
        '```',
        'python3 tools/gen_ref_vectors.py           # regenere et re-verifie tout',
        'python3 tools/gen_ref_vectors.py --check   # verifie les SHA256 sans regenerer',
        '```',
        '',
    ]
    (VECT / 'MANIFEST.md').write_text('\n'.join(lines))
    print(f'\nMANIFEST ecrit : {VECT / "MANIFEST.md"}')

    print()
    if FAIL:
        print(f'{len(FAIL)} echec(s) :')
        for f in FAIL:
            print(' -', f)
        return 1
    print('C5 : tous les vecteurs generes et verifies')
    return 0


if __name__ == '__main__':
    if '--check' in sys.argv:
        sys.exit(check_sha())
    sys.exit(main())
