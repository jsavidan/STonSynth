#!/usr/bin/env python3
"""Génération et vérification des vecteurs PCM de référence AT2150A
(domaine FPGA 2 MHz — spec 0.3, arbitrages propriétaire du 21/12/2026).

Usage : python3 tools/gen_ref_vectors.py [-v] [--verify-determinism]
        python3 tools/gen_ref_vectors.py --check

DOMAINE (figé par arbitrage propriétaire du 21/12/2026) : les 25 vecteurs
vivent dans le domaine du DUT FPGA — Fs = 2 MHz (cadence native du chemin
audio YM du core MiST, qualifiée par inspection HDL : audio.v .CLK(clk_2),
YM2149_volmix.vhd p_op_mixer à chaque front montant). Format .raw inchangé :
int16 mono little-endian. Entrée = mix YM unipolaire int16 du programme de
notes standard rendu à 2 MHz par le modèle YM indépendant
`tools/ym2149_ref.py` paramétré AUDIO_FREQ = 2 MHz ; convention
x = ym16 << 14 (identique à l'émulateur, spec 5.7) ; sortie filtrée =
y >> 14 saturée int16.

RÉFÉRENCE : les vecteurs sont générés depuis le modèle de référence
« matériau-réaliste » `tools/at2150_model.py` (arithmétique 'fpga' : LUT
partielle a1 delta 27b + g(c) 128×26b + k 16×33b = 59 152 bits ≈ 8 M9K,
a2 = (g·a1)>>30 puis a3 = (g·a2)>>30 produits chaînés dans l'ordre du HDL).
Le cross-check FPGA (jalon M3.5) pilote le DUT filtre en simulation avec la
séquence x des vecteurs et compare BIT-EXACT, sans tolérance (spec 5.6
stricte : mêmes vecteurs PCM).

Émulateur : INCHANGÉ (LUT complète, rendu 48 kHz) — plateforme de
développement. Son écart avec le présent set (≤ 1 LSB int16 mesuré à 48 kHz,
voir `tools/at2150_model.py --gap48k`) est assumé et documenté ; sa
conformité continue d'être portée par les suites existantes
(test_at2150_q30.py, test_at2150_regs.py, test_midisyn*.py), indépendantes
de vectors/.

Ancien set 48 kHz : figé dans `vectors-48k-archive/` (pas de double
maintenance) ; la preuve C5/C6 validée reste dans l'historique git
(commits 3cba48d « chantier de conformité spec rev 0.2 (C0-C6) » et
dffff38 « passe de consolidation M1/M2-bis », MANIFEST 48 kHz avec SHA256).

Cross-check sur préfixe (si la simulation HDL complète est trop lente en
M3.5) : autorisé à condition que la longueur soit UNIFORME pour les 25
vecteurs (vérifiée à la génération) et documentée au MANIFEST.

Modes :
  python3 tools/gen_ref_vectors.py                 régénère et re-vérifie tout
  python3 tools/gen_ref_vectors.py --check         vérifie les .raw contre les
                                                   SHA256 du MANIFEST, SANS
                                                   régénérer (cross-check FPGA)
  python3 tools/gen_ref_vectors.py --verify-determinism
                                                   régénère dans un répertoire
                                                   temporaire et compare les
                                                   SHA256 (déterminisme)

Code de sortie : 0 si tout passe, 1 sinon.
"""
import hashlib
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))

import ym2149_ref
import at2150_model as M

VECT = ROOT / 'vectors'

# Domaine FPGA figé (arbitrage 21/12/2026)
FS = 2_000_000.0
ARITH = M.ARITH_FPGA
# Bascule de MODE du vecteur modeswitch : 20000 échantillons à 48 kHz,
# mise à l'échelle au domaine 2 MHz (même position musicale).
SWITCH_AT_48K = 20000
SWITCH_AT = round(SWITCH_AT_48K * FS / 48000.0)   # 833333

FAIL = []


def check(tag, cond, detail=''):
    print(f"[{'PASS' if cond else 'FAIL'}] {tag}" + (f'  ({detail})' if detail else ''))
    if not cond:
        FAIL.append(tag)
    return cond


def sha256_of(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_raw(path, samples):
    """Écrit un .raw int16 mono little-endian."""
    with open(path, 'wb') as f:
        f.write(struct.pack('<%dh' % len(samples), *samples))


def read_raw(path):
    data = Path(path).read_bytes()
    n = len(data) // 2
    return list(struct.unpack('<%dh' % n, data[:n * 2]))


def check_sha():
    """Vérifie les vecteurs .raw présents contre les empreintes SHA256 du
    MANIFEST, SANS régénérer — usage : cross-check d'une implémentation
    tierce (FPGA, jalon M3) contre la référence figée."""
    manifest = VECT / 'MANIFEST.md'
    if not manifest.exists():
        print('FAIL : vectors/MANIFEST.md absent')
        return 1
    rows = re.findall(r'^\| `([^`]+\.raw)` \| `([0-9a-f]{64})` \|$',
                      manifest.read_text(), re.M)
    if not rows:
        print('FAIL : aucune empreinte SHA256 trouvée dans MANIFEST.md')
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


def render_ym(shape):
    """Rend le programme standard à 2 MHz avec le modèle YM indépendant."""
    ym2149_ref.AUDIO_FREQ = FS          # paramétrage du global module
    return ym2149_ref.render_std_program(shape)


def filter_vec(x_ym16, mode, c, r, v, mode_seq=None):
    """Filtre une séquence d'entrée ym16 (int16 unipolaire) avec le modèle
    matériau-réaliste ; retourne la sortie int16 (y>>14 saturé)."""
    x_q30 = [s << 14 for s in x_ym16]           # convention x = ym16 << 14
    y_seq, nclip = M.run_filter(x_q30, mode, c, r, v, fs=FS, arith=ARITH,
                                 mode_seq=mode_seq)
    out, nsat = M.output_int16(y_seq)
    return out, nclip, nsat


def generate(outdir):
    """Génère les 25 vecteurs dans outdir. Retourne (results, lengths)."""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    results = []   # (fichier, description, vérification) pour le MANIFEST

    # --- entrée de référence : bypass du programme standard (shape 0x09) ---
    print('rendu YM 2 MHz : bypass_std (shape 0x09)...')
    bypass = render_ym(0x09)
    write_raw(outdir / 'bypass_std.raw', bypass)
    n = len(bypass)
    results.append(('bypass_std.raw',
                    'Bypass du programme standard (4 notes 478/379/319/239 '
                    'de 220 ms + queue 250 ms), rendu 2 MHz — séquence '
                    'd\'entrée x des vecteurs filtrés (x = ym16 << 14)',
                    f'modèle YM indépendant ym2149_ref.py à 2 MHz '
                    f'(n={n}, max={max(bypass)})'))

    # --- les 16 formes d'enveloppe (bypass, 2 MHz) ---
    print('rendu YM 2 MHz : 16 formes d\'enveloppe...')
    shapes_ok = True
    for s in range(16):
        pcm = render_ym(s)
        write_raw(outdir / f'env_shape_{s:02d}.raw', pcm)
        if len(pcm) != n:
            shapes_ok = False
    check('les 16 formes d\'enveloppe rendues à 2 MHz, longueur uniforme',
          shapes_ok, f'n={n}')
    results.append(('env_shape_00..15.raw',
                    'Les 16 formes d\'enveloppe (bypass), rendues 2 MHz',
                    f'modèle YM indépendant ym2149_ref.py à 2 MHz, '
                    f'longueur uniforme n={n} : {"OUI" if shapes_ok else "NON"}'))

    # --- vecteurs filtrés (modèle matériau-réaliste, arith fpga, 2 MHz) ---
    x_ym16 = bypass
    filtered = [
        ('hp_r0.raw', 2, 70, 0, 64, 'HP res=0 (k=2,000 non saturé)'),
        ('hp_r1.raw', 2, 70, 1, 64, 'HP res=1 (k=1,3636)'),
        ('hp_r2.raw', 2, 70, 2, 64, 'HP res=2 (k=1,0345)'),
        ('extrema_cutoff0.raw', 0, 0, 12, 64, 'CUTOFF=0 (40 Hz)'),
        ('extrema_cutoff127.raw', 0, 127, 12, 64, 'CUTOFF=127 (12 kHz)'),
        ('extrema_vol0.raw', 0, 70, 12, 0, 'VOLUME=0 (silence)'),
        ('extrema_vol127.raw', 0, 70, 12, 127, 'VOLUME=127 (gain ~x1,98)'),
    ]
    lengths = {n}
    for fname, mode, c, r, v, desc in filtered:
        print(f'filtre 2 MHz : {fname} (mode={mode} c={c} r={r} v={v})...')
        out, nclip, nsat = filter_vec(x_ym16, mode, c, r, v)
        write_raw(outdir / fname, out)
        lengths.add(len(out))
        results.append((fname, desc,
                        f'modèle matériau-réaliste at2150_model.py (arith fpga, '
                        f'Fs=2 MHz) — référence du cross-check FPGA bit-exact '
                        f'[clip chemin={nclip}, sat sortie={nsat}]'))

    # --- transition de MODE LP->HP sans reset d'intégrateurs (spec 4.4) ---
    print(f'filtre 2 MHz : modeswitch_lp_hp (bascule à l\'échantillon {SWITCH_AT})...')
    mode_seq = [0] * SWITCH_AT + [2] * (n - SWITCH_AT)
    out, nclip, nsat = filter_vec(x_ym16, 0, 70, 12, 64, mode_seq=mode_seq)
    write_raw(outdir / 'modeswitch_lp_hp.raw', out)
    lengths.add(len(out))
    results.append(('modeswitch_lp_hp.raw',
                    f'Transition de MODE LP->HP à l\'échantillon {SWITCH_AT} '
                    f'(mise à l\'échelle de {SWITCH_AT_48K} à 48 kHz), SANS reset '
                    'des intégrateurs (spec 4.4)',
                    f'modèle matériau-réaliste à états continus '
                    f'[clip chemin={nclip}, sat sortie={nsat}]'))

    return results, lengths


def manifest_text(results, lengths):
    n = lengths.pop() if len(lengths) == 1 else sorted(lengths)
    lines = [
        '# Vecteurs PCM de référence AT2150A — DOMAINE FPGA 2 MHz (spec 0.3)',
        '',
        'Générés par `tools/gen_ref_vectors.py` depuis le modèle de référence',
        '« matériau-réaliste » `tools/at2150_model.py` (arithmétique \'fpga\' :',
        'LUT partielle a1 delta 27 bits + g(c) 128×26 bits + k 16×33 bits =',
        '59 152 bits ≈ 8 M9K ; a2 = (g·a1)>>30 puis a3 = (g·a2)>>30, produits',
        'chaînés dans l\'ordre du HDL). Arbitrages propriétaire du 21/12/2026.',
        '',
        '## Domaine (figé)',
        '',
        f'- **Fs = {int(FS)} Hz** — cadence native du chemin audio YM du core',
        '  MiST (qualifiée par inspection HDL : `audio.v` `.CLK(clk_2)`,',
        '  `YM2149_volmix.vhd` `p_op_mixer` mis à jour à chaque front montant).',
        '- Format `.raw` : int16 mono little-endian (inchangé).',
        f'- Longueur : **{n} échantillons** par vecteur, UNIFORME pour les 25',
        '  (condition du cross-check sur préfixe autorisé en M3.5).',
        '- Entrée des vecteurs filtrés : mix YM unipolaire int16 du programme',
        '  standard rendu à 2 MHz par le modèle YM indépendant',
        '  `tools/ym2149_ref.py` (AUDIO_FREQ = 2 MHz) ; convention',
        '  **x = ym16 << 14** (identique à l\'émulateur, spec 5.7).',
        '- Sortie filtrée : **y >> 14 saturée int16** (conversion de sortie spec',
        '  5.6/5.7, décalage arithmétique).',
        f'- Vecteur modeswitch : bascule LP->HP à l\'échantillon {SWITCH_AT}',
        f'  (mise à l\'échelle de {SWITCH_AT_48K} échantillons à 48 kHz).',
        '',
        '## Rôle et cross-check FPGA (jalon M3.5)',
        '',
        'Ces vecteurs sont la référence de l\'instrument. Le cross-check FPGA',
        'pilote le DUT filtre en simulation avec la séquence x des vecteurs',
        '(x = ym16 << 14) et compare la sortie **bit-exact**, sans tolérance',
        '(spec 5.6 stricte : mêmes vecteurs PCM). Vérification d\'intégrité du',
        'set : `python3 tools/gen_ref_vectors.py --check` (SHA256 ci-dessous).',
        'Cross-check sur préfixe autorisé si la simulation complète est trop',
        f'lente : longueur uniforme {n} documentée ci-dessus.',
        '',
        '## Émulateur (plateforme de développement, inchangé)',
        '',
        'L\'émulateur STonSynth reste inchangé (LUT complète, rendu 48 kHz).',
        'Son écart avec le présent set est assumé et documenté : ≤ 1 LSB int16',
        'mesuré à 48 kHz (`python3 tools/at2150_model.py --gap48k`). Sa',
        'conformité continue d\'être portée par les suites existantes',
        '(`tools/test_at2150_q30.py`, `tools/test_at2150_regs.py`,',
        '`tools/test_midisyn.py`, `tools/test_midisyn_hatari.py`,',
        '`tools/test_ym_baseline.py`, `tools/test_wraptest.py`), indépendantes',
        'de vectors/.',
        '',
        '## Ancien set 48 kHz (archive figée)',
        '',
        'L\'ancien set 48 kHz (captures émulateur, chantier C5) est figé dans',
        '`vectors-48k-archive/` — pas de double maintenance. La preuve C5/C6',
        'déjà validée reste dans l\'historique git : commits `3cba48d`',
        '(\"chantier de conformité spec rev 0.2 (C0-C6)\") et `dffff38`',
        '(\"passe de consolidation M1/M2-bis\"), dont le MANIFEST 48 kHz avec',
        'empreintes SHA256.',
        '',
        '## Vecteurs',
        '',
        '| Fichier | Contenu | Vérification |',
        '|---|---|---|',
    ]
    for fname, desc, verif in results:
        lines.append(f'| `{fname}` | {desc} | {verif} |')
    lines += [
        '',
        '## Empreintes SHA256 (référence figée)',
        '',
        'Les fichiers `.raw` sont exclus du suivi git (`*.raw` dans `.gitignore`,',
        'convention du repo) ; ils se régénèrent déterministement par la commande',
        'ci-dessous. Les empreintes ci-après figent la référence : le cross-check',
        'FPGA (jalon M3) doit produire des sorties identiques. Vérification SANS',
        'régénérer : `python3 tools/gen_ref_vectors.py --check`.',
        '',
        '| Fichier | SHA256 |',
        '|---|---|',
    ]
    for p in sorted(VECT.glob('*.raw')):
        lines.append(f'| `{p.name}` | `{sha256_of(p)}` |')
    lines += [
        '',
        '## Reproductibilité',
        '',
        '```',
        'python3 tools/gen_ref_vectors.py                  # régénère et re-vérifie tout',
        'python3 tools/gen_ref_vectors.py --check          # vérifie les SHA256 sans régénérer',
        'python3 tools/gen_ref_vectors.py --verify-determinism  # régénère et compare les SHA256',
        '```',
        '',
    ]
    return '\n'.join(lines)


def main():
    args = sys.argv[1:]
    if '--check' in args:
        return check_sha()

    verbose = '-v' in args
    VECT.mkdir(exist_ok=True)

    if '--verify-determinism' in args:
        tmp = tempfile.mkdtemp(prefix='at2150_vectors_determinism_')
        print(f'régénération de contrôle dans {tmp}...')
        generate(tmp)
        bad = 0
        for p in sorted(VECT.glob('*.raw')):
            q = Path(tmp) / p.name
            if not q.exists() or sha256_of(p) != sha256_of(q):
                print(f'[FAIL] déterminisme : {p.name} diffère')
                bad += 1
        print(f'déterminisme : {25 - bad}/25 identiques' if not bad else f'{bad} différences')
        return 1 if bad else 0

    print(f'génération des 25 vecteurs — domaine FPGA Fs={int(FS)} Hz, '
          f'arith {ARITH}...')
    results, lengths = generate(VECT)

    # --- contrôles de cohérence ---
    check('longueur UNIFORME pour les 25 vecteurs (condition cross-check '
          'sur préfixe)', len(lengths) == 1, f'longueurs={sorted(lengths)}')
    n = next(iter(lengths))
    bypass = read_raw(VECT / 'bypass_std.raw')
    check('séquence d\'entrée non triviale (signal présent)',
          n > 100000 and max(bypass) > 1000, f'n={n} max={max(bypass)}')
    vol0 = read_raw(VECT / 'extrema_vol0.raw')
    check('extrema_vol0.raw (VOLUME=0) : silence total',
          all(v == 0 for v in vol0), f'max={max(abs(v) for v in vol0)}')
    nraw = len(list(VECT.glob('*.raw')))
    check('25 vecteurs .raw générés', nraw == 25, f'{nraw}/25')

    # --- MANIFEST ---
    (VECT / 'MANIFEST.md').write_text(manifest_text(results, set(lengths)))
    check('MANIFEST.md écrit avec empreintes SHA256', (VECT / 'MANIFEST.md').exists())

    print()
    if FAIL:
        print(f'{len(FAIL)} échec(s) :')
        for f in FAIL:
            print(f' - {f}')
        return 1
    print('génération 2 MHz : tous les contrôles passent')
    print('vérification des empreintes :')
    return check_sha()


if __name__ == '__main__':
    sys.exit(main())
