#!/usr/bin/env python3
"""Tests registres AT2150A — passe de consolidation M1/M2-bis (spec rev 0.2).

Couvre les criteres de la section 7.2 qui n'avaient pas de test automatise :
  - relecture des valeurs de reset (section 3.2) : CTRL=0 (EN=0, MODE=LP),
    CUTOFF=80, RESONANCE=0, VOLUME=64, STATUS.CLIP=0 ;
  - ID=$50 / REV=$01 (section 4.3) ;
  - STATUS bit0 = miroir de CTRL.EN (section 4.5), sur bascules EN 0/1/0 ;
  - ecritures 128..255 ignorees sur CUTOFF et VOLUME (sections 5.2/4.10,
    valeur precedente conservee) et registres ID/REV en lecture seule ;
  - transition EN 0->1 avec reset des integrateurs (section 3.4), verifiee
    en PCM contre le modele SVF TPT flottant independant, avec controle de
    decisivite (la variante SANS reset diverge fortement) et verification
    que la plage bypass intermediaire est bit-identique a l'entree.

Infrastructure cote emulateur : commande shell « at2150 poke <offset> <val> »
(ecriture brute via at2150_write_w, SANS clamp — les commandes cutoff/vol
clampent leur argument et ne permettent donc pas de tester le hors-plage) et
capture « at2150 capenswitch » (at2150_capture_enswitch_raw).

Usage : python3 tools/test_at2150_regs.py [-v]
Code de sortie : 0 si tout passe, 1 sinon.
"""
import math
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))

from test_at2150_q30 import run_config, read_raw, max_diff, TOL_LSB

STATUS_RE = re.compile(
    r'AT2150A id=0x([0-9a-f]+) rev=0x([0-9a-f]+) en=(\d) active=(\d) '
    r'clip=(\d) mode=(\w+) cutoff=(\d+) res=(\d+) vol=(\d+)')

FS = 48000.0
OFF_AT, ON_AT = 5000, 8000     # dans la 1re note (0..10559 echantillons)

FAIL = []


def check(tag, cond, detail=''):
    print(f"[{'PASS' if cond else 'FAIL'}] {tag}" + (f'  ({detail})' if detail else ''))
    if not cond:
        FAIL.append(tag)
    return cond


def svf_reference_enswitch(x_seq, mode, cutoff, resonance, volume,
                           off_at, on_at, reset_on_reenable):
    """Modele SVF TPT flottant avec transition EN : bypass strict
    (bit-identique a l'entree) sur [off_at, on_at), etats geles pendant le
    bypass ; a on_at, reset des integrateurs si reset_on_reenable (spec 3.4).
    Ecrit directement depuis la spec rev 0.2 sections 5.2/5.3/5.5/4.10/3.3/3.4."""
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
        if off_at <= i < on_at:
            out.append(ym)           # bypass strict, bit-identique (spec 3.3)
            continue                  # etats geles pendant le bypass
        if i == on_at and reset_on_reenable:
            ic1 = ic2 = 0.0           # spec 3.4 : reset a la transition EN 0->1
        x = ym / 65536.0              # x_q30 = ym << 14 -> x_reel = ym / 2^16
        v3 = x - ic2
        v1 = a1 * ic1 + a2 * v3
        v2 = ic2 + a2 * ic1 + a3 * v3
        ic1 = 2.0 * v1 - ic1
        ic2 = 2.0 * v2 - ic2
        if mode == 'lp':
            y = v2
        elif mode == 'bp':
            y = v1
        else:
            y = x - k * v1 - v2
        y *= gain
        v = math.floor(y * 65536.0)
        out.append(max(-32768, min(32767, v)))
    return out


def main():
    tmp = tempfile.mkdtemp(prefix='at2150_regs_')
    bypass_raw = f'{tmp}/bypass.raw'
    enswitch_raw = f'{tmp}/enswitch.raw'

    commands = [
        'at2150 present on',
        'at2150 reset',
        'at2150 status',                       # S0  : valeurs de reset (3.2)
        'at2150 on hp',
        'at2150 status',                       # S1  : EN=1
        'at2150 off',
        'at2150 status',                       # S2  : EN=0, MODE preserve
        'at2150 poke 0x06 200',
        'at2150 status',                       # S3  : CUTOFF 200 ignore
        'at2150 poke 0x06 127',
        'at2150 status',                       # S4  : CUTOFF 127 accepte
        'at2150 poke 0x06 255',
        'at2150 status',                       # S5  : CUTOFF 255 ignore
        'at2150 poke 0x0C 200',
        'at2150 status',                       # S6  : VOLUME 200 ignore
        'at2150 poke 0x0C 0',
        'at2150 status',                       # S7  : VOLUME 0 accepte
        'at2150 poke 0x0C 255',
        'at2150 status',                       # S8  : VOLUME 255 ignore
        'at2150 poke 0x00 0xFF',
        'at2150 status',                       # S9  : ID en lecture seule
        'at2150 poke 0x02 0xFF',
        'at2150 status',                       # S10 : REV en lecture seule
        f'at2150 cap bypass 70 0 64 {bypass_raw}',
        f'at2150 capenswitch 70 12 64 {OFF_AT} {ON_AT} {enswitch_raw}',
    ]

    def done(text):
        return len(STATUS_RE.findall(text)) >= 11 and text.count('Wrote ') >= 2

    text = run_config(commands, wait_for=done, timeout=180.0)
    st = STATUS_RE.findall(text)
    check('11 lectures de registres capturees (commande at2150 status)',
          len(st) >= 11, f'{len(st)} capturees')
    if len(st) < 11:
        print(text[-3000:])
        return 1

    def f(i, name):
        """champ `name` de la i-eme lecture : tuple (id,rev,en,active,clip,mode,cutoff,res,vol)"""
        idx = {'id': 0, 'rev': 1, 'en': 2, 'active': 3, 'clip': 4,
               'mode': 5, 'cutoff': 6, 'res': 7, 'vol': 8}[name]
        return st[i][idx]

    # --- reset (spec 3.2) + identifiants (spec 4.3) ---
    check('reset 3.2 : CTRL=0 (EN=0, MODE=LP), CUTOFF=80, RES=0, VOL=64, CLIP=0',
          (f(0, 'en'), f(0, 'active'), f(0, 'clip'), f(0, 'mode'),
           f(0, 'cutoff'), f(0, 'res'), f(0, 'vol'))
          == ('0', '0', '0', 'LP', '80', '0', '64'),
          f"en={f(0,'en')} active={f(0,'active')} clip={f(0,'clip')} "
          f"mode={f(0,'mode')} cutoff={f(0,'cutoff')} res={f(0,'res')} vol={f(0,'vol')}")
    check('ID=$50 / REV=$01 (spec 4.3)',
          f(0, 'id') == '50' and f(0, 'rev') == '01',
          f"id=0x{f(0,'id')} rev=0x{f(0,'rev')}")

    # --- STATUS bit0 = miroir de CTRL.EN (spec 4.5) ---
    check('STATUS bit0 miroir EN : EN=1 -> active=1 (mode HP)',
          f(1, 'en') == '1' and f(1, 'active') == '1' and f(1, 'mode') == 'HP',
          f"en={f(1,'en')} active={f(1,'active')} mode={f(1,'mode')}")
    check('STATUS bit0 miroir EN : EN=0 -> active=0 (MODE preserve)',
          f(2, 'en') == '0' and f(2, 'active') == '0' and f(2, 'mode') == 'HP',
          f"en={f(2,'en')} active={f(2,'active')} mode={f(2,'mode')}")

    # --- ecritures hors plage ignorees (spec 5.2 / 4.10) ---
    check('CUTOFF : ecriture 200 ignoree (valeur reset 80 conservee)',
          f(3, 'cutoff') == '80', f"cutoff={f(3,'cutoff')}")
    check('CUTOFF : ecriture 127 acceptee (limite haute)',
          f(4, 'cutoff') == '127', f"cutoff={f(4,'cutoff')}")
    check('CUTOFF : ecriture 255 ignoree (127 conserve)',
          f(5, 'cutoff') == '127', f"cutoff={f(5,'cutoff')}")
    check('VOLUME : ecriture 200 ignoree (valeur reset 64 conservee)',
          f(6, 'vol') == '64', f"vol={f(6,'vol')}")
    check('VOLUME : ecriture 0 acceptee (limite basse)',
          f(7, 'vol') == '0', f"vol={f(7,'vol')}")
    check('VOLUME : ecriture 255 ignoree (0 conserve)',
          f(8, 'vol') == '0', f"vol={f(8,'vol')}")

    # --- registres en lecture seule ---
    check('ID en lecture seule : ecriture 0xFF ignoree (toujours 0x50)',
          f(9, 'id') == '50', f"id=0x{f(9,'id')}")
    check('REV en lecture seule : ecriture 0xFF ignoree (toujours 0x01)',
          f(10, 'rev') == '01', f"rev=0x{f(10,'rev')}")

    # --- transition EN 0->1 : reset des integrateurs (spec 3.4) ---
    x_seq = read_raw(bypass_raw)
    got = read_raw(enswitch_raw)
    check('captures bypass/enswitch de meme longueur',
          len(got) == len(x_seq) and len(got) > 10000,
          f'n={len(got)}/{len(x_seq)}')
    check('plage bypass [%d, %d) bit-identique a l entree (spec 3.3)'
          % (OFF_AT, ON_AT),
          got[OFF_AT:ON_AT] == x_seq[OFF_AT:ON_AT])
    want = svf_reference_enswitch(x_seq, 'lp', 70, 12, 64, OFF_AT, ON_AT, True)
    d = max_diff(got, want)
    check(f'EN 0->1 : reset des integrateurs conforme au modele flottant '
          f'(ecart max <= {TOL_LSB} LSB)', d <= TOL_LSB, f'ecart_max={d} LSB')
    want_bug = svf_reference_enswitch(x_seq, 'lp', 70, 12, 64, OFF_AT, ON_AT, False)
    d_bug = max_diff(got, want_bug)
    check('decisivite : la variante SANS reset des integrateurs diverge '
          'fortement', d_bug > 50, f'ecart variante sans reset={d_bug} LSB')

    print()
    if FAIL:
        print(f'{len(FAIL)} echec(s) :')
        for f_ in FAIL:
            print(' -', f_)
        return 1
    print('registres AT2150A (M1/M2-bis) : tous les controles passent')
    return 0


if __name__ == '__main__':
    sys.exit(main())
