#!/usr/bin/env python3
"""Suite de tests MIDISYN v6 (unison + detune) sur l'emulateur STonSynth.

Usage : python3 tools/test_midisyn.py [-v]

Couvre les exigences de la mission (voir MIDISYN-UNISON-NOTES.md) :
  1. Non-regression mono (comportement v5 sans CC102).
  2. Unison parfait a CC103=0 (registres de periode identiques).
  3. Constance du detune sur 3 notes tres eloignees (48/60/84),
     dans la tolerance de quantification des periodes entieres.
  4. Contre-exemple verrouille : un offset absolu (p+N) donnerait un
     detune variable selon la note (calcule et imprime).
  5. Vol de voix : note la plus ancienne, dup d'abord puis main,
     promotion sur la dup, mort seulement a la derniere voix.
  6. Note Off atomique : aucune voix orpheline.
  7. Bascule unison on/off en cours de tenue : notes tenues intactes.
  8. CC103 en cours de tenue : nouvelles notes seulement.
  9. CC non implementes ignores (aucune ecriture YM).
 10. Notes hors gamme 48..84 ignorees.
 11. Retrigger : pas de slot duplique, un seul OFF libere tout.
 12. Coeur YM2149 historique (at2150 present off) : resultats identiques,
     CC filtre AT2150 ignores (aucun registre d'extension touche).
 13. AT2150A present (cookie AT25) : CC filtre ecrivent dans la fenetre MMIO
     $FF8900 (MOVE.B directs) avec read-modify-write sur CTRL ; aucun
     acces via les selecteurs YM (alias supprime, spec rev 0.2).

Le driver (tools/stonsynth_drive.py) pace les octets MIDI : l'ACIA 6850
emulee n'a qu'un registre de reception, voir le docstring de midi().
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stonsynth_drive import StonSynth

VERBOSE = '-v' in sys.argv


def period(note):
    """Periode YM2149 attendue (table pitch de MIDISYN, notes 48..84)."""
    return round(2_000_000 / (16 * 440 * 2 ** ((note - 69) / 12)))


def cents(ratio):
    return 1200 * math.log2(ratio)


class Suite:
    def __init__(self):
        self.failures = []
        self.count = 0

    def check(self, tag, cond, detail=''):
        self.count += 1
        status = 'PASS' if cond else 'FAIL'
        if not cond:
            self.failures.append(tag)
        line = f'[{status}] {tag}'
        if detail and (VERBOSE or not cond):
            line += f'  ({detail})'
        print(line)

    def summary(self):
        print(f'\n{self.count - len(self.failures)}/{self.count} tests reussis')
        if self.failures:
            print('Echecs :')
            for f in self.failures:
                print('  -', f)
        return 1 if self.failures else 0


def vols(s):
    return (s['volA'], s['volB'], s['volC'])


def pers(s):
    return (s['perA'], s['perB'], s['perC'])


def test_mono_non_regression(su):
    """Sans CC102, comportement v5 strictement monophonique (voix A)."""
    ds = StonSynth()
    try:
        ds.note_on(60, 100); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('mono: ON 60 -> voix A seule, per=478, vol=15',
                 pers(s) == (478, 0, 0) and vols(s) == (15, 0, 0),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_on(62, 100); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('mono: ON 62 -> retrigger voix A, per=426',
                 s['perA'] == 426 and s['volA'] == 15 and s['volB'] == 0,
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_off(60); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('mono: OFF 60 (note non active) ignore',
                 s['perA'] == 426 and s['volA'] == 15,
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_off(62); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('mono: OFF 62 -> voix A muette',
                 s['volA'] == 0, f'vol={vols(s)}')
    finally:
        ds.close()


def test_unison_parfait(su):
    """CC103=0 : les deux voix sortent exactement la meme periode."""
    ds = StonSynth()
    try:
        ds.cc(102, 127); ds.sleep(0.2)
        ds.cc(103, 0); ds.sleep(0.15)
        for note in (48, 60, 84):
            ds.note_on(note, 100); ds.sleep(0.3)
            s = ds.ym_state()
            p = period(note)
            sounding = [(k, s['per' + k]) for k in 'ABC' if s['vol' + k] == 15]
            su.check(f'unison parfait CC103=0 note {note}: 2 voix, periodes egales ({p})',
                     len(sounding) == 2 and all(v == p for _, v in sounding),
                     f'voix={sounding}')
            ds.note_off(note); ds.sleep(0.25)
            s = ds.ym_state()
            su.check(f'unison parfait note {note}: OFF atomique (silence)',
                     vols(s) == (0, 0, 0), f'vol={vols(s)}')
    finally:
        ds.close()


def test_detune_constance(su):
    """CC103=127 (50 cents) : meme ecart RELATIF sur notes graves et aigues."""
    ds = StonSynth()
    try:
        ds.cc(102, 127); ds.sleep(0.2)
        ds.cc(103, 127); ds.sleep(0.15)
        for note in (48, 60, 84):
            ds.note_on(note, 100); ds.sleep(0.3)
            s = ds.ym_state()
            p = period(note)
            sounding = sorted(s['per' + k] for k in 'ABC' if s['vol' + k] == 15)
            ok = len(sounding) == 2 and sounding[0] == p
            measured = None
            if ok:
                p2 = sounding[1]
                measured = cents(p2 / p)
                # Tolerance de quantification : +/- 1 periode entiere.
                tol = cents(1 + 1.0 / p) + 0.5
                ok = abs(measured - 50.0) <= tol
            su.check(f'detune 50c note {note}: p={p} -> p2={sounding[1] if len(sounding)>1 else "?"} '
                     f'({measured:.1f} cents, tol +/-{cents(1+1.0/p):.1f})' if measured else
                     f'detune 50c note {note}: allocation inattendue {sounding}',
                     ok, f'voix={sounding}')
            ds.note_off(note); ds.sleep(0.25)
    finally:
        ds.close()


def test_contre_exemple_offset_absolu(su):
    """Verrouille le choix du pourcentage : p+N donnerait un detune variable."""
    print('\nContre-exemple de reference (offset absolu p+14, calcule) :')
    values = []
    for note in (48, 60, 84):
        p = period(note)
        c = cents((p + 14) / p)
        values.append(c)
        print(f'  note {note:3d} : p={p:4d}, p+14 -> {c:6.1f} cents')
    su.check('contre-exemple : offset absolu = detune variable (25/50/193 cents)',
             abs(values[0] - 25.2) < 1 and abs(values[1] - 50.0) < 1
             and abs(values[2] - 192.6) < 2,
             f'{values}')


def test_vol_de_voix(su):
    """3 notes tenues avec unison : la 4e demande vole la plus ancienne,
    dup d'abord puis main ; promotion sur la dup ; mort a la derniere voix."""
    ds = StonSynth()
    try:
        ds.cc(102, 127); ds.sleep(0.2)
        ds.cc(103, 0); ds.sleep(0.15)
        ds.note_on(60, 100); ds.sleep(0.25)   # 60 : A(main) + B(dup)
        ds.note_on(64, 100); ds.sleep(0.25)   # 64 : C(main) + vole B(dup de 60)
        s = ds.ym_state()
        su.check('vol 1/2 : ON 64 vole le DUP de la note 60 (60 garde son main A)',
                 pers(s) == (478, 379, 379) and vols(s) == (15, 15, 15),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_on(67, 100); ds.sleep(0.3)    # 67 : vole main A (60 meurt), puis dup B (64 garde C)
        s = ds.ym_state()
        su.check('vol 2/2 : ON 67 vole le MAIN de 60 (60 meurt) puis le DUP de 64',
                 pers(s) == (319, 319, 379) and vols(s) == (15, 15, 15),
                 f'per={pers(s)} vol={vols(s)}')
        # OFF de la note morte (60) : ignore, aucune voix ne bouge.
        ds.note_off(60); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('OFF 60 (note deja morte par le vol) : ignore, rien ne bouge',
                 pers(s) == (319, 319, 379) and vols(s) == (15, 15, 15),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_off(64); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('OFF 64 : ne libere que sa voix C (A+B = 67 continuent)',
                 vols(s) == (15, 15, 0), f'vol={vols(s)}')
        ds.note_off(67); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('OFF 67 : silence total (A+B liberes ensemble)',
                 vols(s) == (0, 0, 0), f'vol={vols(s)}')
    finally:
        ds.close()


def test_promotion(su):
    """Une note qui perd son MAIN est promue sur sa DUP (continue a sonner)."""
    ds = StonSynth()
    try:
        ds.cc(102, 127); ds.sleep(0.2)
        ds.note_on(60, 100); ds.sleep(0.25)   # 60 : A + B
        ds.cc(102, 0); ds.sleep(0.15)          # retour mono
        ds.note_on(64, 100); ds.sleep(0.3)     # mono force A : 60 perd son main
        s = ds.ym_state()
        su.check('promotion : 60 perd le main A mais continue sur sa dup B (promue)',
                 s['perA'] == 379 and s['perB'] == 478
                 and vols(s) == (15, 15, 0),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_off(60); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('OFF 60 apres promotion : libere B (sa voix promue), A (64) continue',
                 vols(s) == (15, 0, 0), f'vol={vols(s)}')
        ds.note_off(64); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('OFF 64 : silence total', vols(s) == (0, 0, 0), f'vol={vols(s)}')
    finally:
        ds.close()


def test_switch_mode_mid_note(su):
    """Bascule unison on/off pendant une tenue : notes tenues intactes."""
    ds = StonSynth()
    try:
        # mono -> unison
        ds.note_on(60, 100); ds.sleep(0.25)
        ds.cc(102, 127); ds.sleep(0.2)
        s = ds.ym_state()
        su.check('switch mono->unison : note tenue inchangee (1 voix)',
                 pers(s) == (478, 0, 0) and vols(s) == (15, 0, 0),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_on(64, 100); ds.sleep(0.3)
        s = ds.ym_state()
        su.check('switch mono->unison : la NOUVELLE note prend 2 voix',
                 pers(s) == (478, 379, 379) and vols(s) == (15, 15, 15),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_off(60); ds.sleep(0.2)
        ds.note_off(64); ds.sleep(0.25)
        # unison -> mono
        ds.note_on(60, 100); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('pre-switch unison->mono : ON 60 prend 2 voix',
                 vols(s) == (15, 15, 0), f'vol={vols(s)}')
        ds.cc(102, 0); ds.sleep(0.2)
        s = ds.ym_state()
        su.check('switch unison->mono : note tenue garde ses 2 voix',
                 vols(s) == (15, 15, 0), f'vol={vols(s)}')
        ds.note_off(60); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('OFF 60 apres switch : libere ses 2 voix ensemble',
                 vols(s) == (0, 0, 0), f'vol={vols(s)}')
    finally:
        ds.close()


def test_cc103_mid_note(su):
    """Changement de CC103 pendant une tenue : nouvelles notes seulement."""
    ds = StonSynth()
    try:
        ds.cc(102, 127); ds.sleep(0.2)
        ds.cc(103, 0); ds.sleep(0.15)
        ds.note_on(60, 100); ds.sleep(0.3)
        ds.cc(103, 127); ds.sleep(0.2)
        s = ds.ym_state()
        su.check('CC103 mid-note : note tenue inchangee (478/478)',
                 pers(s) == (478, 478, 0) and vols(s) == (15, 15, 0),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_on(64, 100); ds.sleep(0.3)
        s = ds.ym_state()
        # 64 : main C=379, dup (volee a 60) B=390 (379 x 2^(50/1200) = 390.1)
        su.check('CC103 mid-note : la nouvelle note recoit le nouveau detune (379/390)',
                 s['perC'] == 379 and s['perB'] == 390 and s['perA'] == 478,
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_off(60); ds.sleep(0.2)
        ds.note_off(64); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('CC103 mid-note : OFF final, silence total',
                 vols(s) == (0, 0, 0), f'vol={vols(s)}')
    finally:
        ds.close()


def test_cc_ignores(su):
    """Tout CC non implemente est ignore, sans effet de bord."""
    ds = StonSynth()
    try:
        m = ds.trace_mark()
        for cc in (1, 20, 64, 100, 101, 104, 120, 127):
            ds.cc(cc, 100); ds.sleep(0.1)
        w = ds.writes_since(m)
        su.check('CC non implementes (1,20,64,100,101,104,120,127) : aucune ecriture YM',
                 w == [], f'ecritures={w}')
        # Notes hors gamme ignores sans ecriture.
        m = ds.trace_mark()
        ds.note_on(40, 100); ds.sleep(0.15)
        ds.note_on(90, 100); ds.sleep(0.15)
        ds.note_off(40); ds.sleep(0.15)
        w = ds.writes_since(m)
        su.check('notes hors gamme 48..84 (40, 90) : ignorees, aucune ecriture',
                 w == [], f'ecritures={w}')
    finally:
        ds.close()


def test_retrigger(su):
    """Retrigger de la meme note : pas de slot duplique, un OFF libere tout."""
    ds = StonSynth()
    try:
        ds.cc(102, 127); ds.sleep(0.2)
        ds.note_on(60, 100); ds.sleep(0.25)
        ds.note_on(60, 100); ds.sleep(0.3)
        s = ds.ym_state()
        su.check('retrigger ON 60 x2 : toujours 2 voix exactement (A+B)',
                 pers(s) == (478, 478, 0) and vols(s) == (15, 15, 0),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_off(60); ds.sleep(0.3)
        s = ds.ym_state()
        su.check('retrigger : UN seul OFF 60 libere les 2 voix (pas d orpheline)',
                 vols(s) == (0, 0, 0), f'vol={vols(s)}')
    finally:
        ds.close()


def test_ym2149_seul(su):
    """Coeur historique sans AT2150A : resultats identiques, aucun registre
    d'extension touche (CC filtre ignores)."""
    ds = StonSynth(pre_commands=['at2150 present off'])
    try:
        ds.cc(102, 127); ds.sleep(0.2)
        ds.cc(103, 127); ds.sleep(0.15)
        ds.note_on(60, 100); ds.sleep(0.3)
        s = ds.ym_state()
        su.check('YM2149 seul : unison+detune identiques (478/492)',
                 s['perA'] == 478 and s['perB'] == 492 and vols(s) == (15, 15, 0),
                 f'per={pers(s)} vol={vols(s)}')
        ds.note_on(64, 100); ds.sleep(0.25)
        ds.note_on(67, 100); ds.sleep(0.3)
        s = ds.ym_state()
        # CC103=127 toujours actif : la dup volede porte la periode DETTUNEE
        # de la nouvelle note (319 x 2^(50/1200) = 328.3 -> 328).
        su.check('YM2149 seul : vol de voix identique (319/328/379, dup detunee)',
                 pers(s) == (319, 328, 379) and vols(s) == (15, 15, 15),
                 f'per={pers(s)} vol={vols(s)}')
        # CC filtre AT2150 apres des notes : doivent etre ignores
        # (le flag chip ne doit pas etre corrompu par l'allocateur).
        m = ds.trace_mark()
        ds.cc(74, 100); ds.sleep(0.15)
        ds.cc(71, 100); ds.sleep(0.15)
        ds.cc(7, 64); ds.sleep(0.15)
        w = ds.writes_since(m)
        su.check('YM2149 seul : CC filtre (7/71/74) ignores apres des notes, '
                 'aucun registre d extension touche', w == [], f'ecritures={w}')
        su.check('YM2149 seul : aucune ecriture dans la fenetre MMIO $FF8900 '
                 '(cookie absent, spec 4.1/4.11)', ds.mmio_writes() == [],
                 f'mmio={ds.mmio_writes()}')
        ds.note_off(60); ds.sleep(0.15)
        ds.note_off(64); ds.sleep(0.15)
        ds.note_off(67); ds.sleep(0.25)
        s = ds.ym_state()
        su.check('YM2149 seul : OFF final, silence total',
                 vols(s) == (0, 0, 0), f'vol={vols(s)}')
    finally:
        ds.close()


def test_at2150_mmio(su):
    """AT2150A present (cookie AT25 detecte au boot) : les CC filtre ecrivent
    dans la fenetre MMIO independante $FF8900 par MOVE.B directs (spec rev
    0.2 sections 4.1/4.2/4.11), jamais via les selecteurs YM $FF8800/$FF8802,
    et CC75/CC76 font un read-modify-write sur CTRL preservant l'autre champ."""
    ds = StonSynth()
    try:
        ds.note_on(60, 100); ds.sleep(0.25)
        m = ds.mmio_mark()
        ds.cc(74, 100); ds.sleep(0.15)   # CUTOFF    -> $FF8906
        ds.cc(71, 96); ds.sleep(0.15)    # RESONANCE -> $FF8908 (96>>3 = 12)
        ds.cc(7, 64); ds.sleep(0.15)     # VOLUME    -> $FF890C
        ds.cc(75, 100); ds.sleep(0.15)    # MODE HP   -> CTRL = 4 (EN preserve a 0)
        ds.cc(76, 127); ds.sleep(0.15)   # EN on     -> CTRL = 5 (MODE preserve)
        ds.cc(75, 0); ds.sleep(0.15)     # MODE LP   -> CTRL = 1 (EN preserve a 1)
        ds.cc(76, 0); ds.sleep(0.15)      # EN off    -> CTRL = 0 (MODE preserve)
        w = ds.mmio_since(m)
        su.check('AT2150 MMIO : CC filtre -> $FF8900 (cutoff/res/vol) + RMW CTRL '
                 '(mode/en preservent l autre champ)',
                 w == [(0x06, 100), (0x08, 12), (0x0C, 64),
                       (0x04, 4), (0x04, 5), (0x04, 1), (0x04, 0)],
                 f'ecritures={w}')
        bad = [x for x in ds.trace_writes() if x[0] >= 16]
        su.check('AT2150 MMIO : aucune ecriture via selecteur YM >= 16 (alias supprime)',
                 not bad, f'bad={bad}')
        ds.note_off(60); ds.sleep(0.25)
    finally:
        ds.close()


def main():
    su = Suite()
    test_mono_non_regression(su)
    test_unison_parfait(su)
    test_detune_constance(su)
    test_contre_exemple_offset_absolu(su)
    test_vol_de_voix(su)
    test_promotion(su)
    test_switch_mode_mid_note(su)
    test_cc103_mid_note(su)
    test_cc_ignores(su)
    test_retrigger(su)
    test_ym2149_seul(su)
    test_at2150_mmio(su)
    return su.summary()


if __name__ == '__main__':
    sys.exit(main())
