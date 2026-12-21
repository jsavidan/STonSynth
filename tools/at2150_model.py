#!/usr/bin/env python3
"""Modèle de référence AT2150A — arithmétique exacte, paramétré par Fs.

DEUX arithmétiques (spec AT2150A, arbitrages propriétaire du 21/12/2026) :

  ARITH_EMULATOR = 'emulator' — miroir exact de l'implémentation STonSynth
    (machine/audio.c : LUT complète a1/a2/a3[128][16] + k[16], llround Q2.30).
    Validé BIT-EXACT (0 LSB) contre les captures de l'émulateur à 48 kHz
    (--selftest48k). Hérité du chantier C3/C5 ; l'émulateur reste inchangé
    (plateforme de développement, rendu 48 kHz).

  ARITH_FPGA = 'fpga' — modèle « matériau-réaliste » : réplique EXACTEMENT
    l'arithmétique retenue pour le FPGA (jalon M3, arbitrage 21/12/2026) :
      - LUT PARTIELLE aux largeurs figées : a1 stocké en delta
        (2^30 − a1) sur 27 bits, g(c) sur 128×26 bits, k(r) sur 16×33 bits
        (total 59 152 bits ≈ 8 M9K) ;
      - a1 = 2^30 − delta (additionneur) ;
      - a2 = (g·a1) >> 30 puis a3 = (g·a2) >> 30, produits CHAÎNÉS dans
        cet ordre, troncature vers zéro à chaque étape (valeurs positives,
        jamais saturantes par construction → clamp SANS signalement CLIP,
        comme le stockage LUT spec 5.6) ;
      - le reste du chemin (SVF TPT, mul_q30 tronquant vers zéro avec CLIP,
        saturations, MODE=11→LP, gain volume<<24, sortie y>>14 arithmétique
        saturée int16) est IDENTIQUE à l'arithmétique émulateur.
    C'est la référence de l'instrument : les 25 golden vectors (domaine
    FPGA 2 MHz) sont régénérés depuis CE modèle, et le cross-check FPGA
    (M3.5) est bit-exact contre eux, sans tolérance (spec 5.6 stricte).

Sémantique commune (miroir de machine/audio.c, à ne pas « améliorer ») :
  - mul_q30 : produit étendu puis DIVISION ENTIÈRE par 2^30 (troncature vers
    ZÉRO), puis saturation Q2.30 [-4 ; 4-2^-30] avec signalement CLIP ;
  - v3 = sat(x - ic2) ; v1 = sat(mul(a1,ic1) + mul(a2,v3)) ;
    v2 = sat(ic2 + mul(a2,ic1) + mul(a3,v3)) ;
    ic1 = sat(2*v1 - ic1) ; ic2 = sat(2*v2 - ic2) ;
  - mode : LP -> y=v2, BP -> y=v1, HP -> y=sat(x - mul(k,v1) - v2),
    MODE=11 (défaut) -> y=v2 (comme LP) ;
  - y = mul(y, gain_q30), gain_q30 = volume << 24 ;
  - sortie : out = y >> 14 (décalage ARITHMÉTIQUE, floor), saturé int16,
    saturation -> CLIP ;
  - EN=0 : bypass strict ; EN 0->1 : intégrateurs à zéro ; capture atomique
    des paramètres à la frontière d'échantillon (spec 5.8).

Largeurs figées (spec 0.3, mesurées à Fs=2 MHz — vérifiées à la construction,
toute valeur hors largeur lève une erreur) :
  a1 delta 27 bits (max 39 367 229), g(c) 26 bits (max 20 241 954),
  k 33 bits (max 2^31 = k=2,000 à r=0).

Usage :
  python3 tools/at2150_model.py --selftest48k          # 0 LSB vs émulateur (arith emulator)
  python3 tools/at2150_model.py --gap48k                # écart arith fpga vs émulateur 48 kHz (informatif)
  python3 tools/at2150_model.py --lut-hex DIR --fs 2000000 --arith fpga
"""
import math
import os
import sys

Q30_ONE = 1 << 30
Q30_MAX = 4 * Q30_ONE - 1          # 4 - 2^-30
Q30_MIN = -4 * Q30_ONE             # -4

ARITH_EMULATOR = 'emulator'
ARITH_FPGA = 'fpga'

# Largeurs figées de la LUT partielle FPGA (spec 0.3, arbitrage 21/12/2026)
W_A1_DELTA = 27     # a1 stocké en delta = 2^30 - a1
W_G = 26            # g(c), 128 entrées
W_K = 33            # k(r), 16 entrées (k=2,000 = 2^31 à r=0)

STONSYNTH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- utilitaires

def llround(x):
    """llround C : arrondi au plus proche, moitié éloignée de zéro."""
    if x >= 0:
        return int(math.floor(x + 0.5))
    return int(math.ceil(x - 0.5))


def div_trunc(a, b):
    """Division entière C : troncature vers zéro (pas floor)."""
    if a >= 0:
        return a // b
    return -((-a) // b)


def fits_signed(v, w):
    return -(1 << (w - 1)) <= v <= (1 << (w - 1)) - 1


def clamp_q30(v):
    """Saturation Q2.30 SANS signalement CLIP (stockage LUT / coefficients,
    spec 5.6 — valeurs dans la plage par construction)."""
    if v > Q30_MAX:
        return Q30_MAX
    if v < Q30_MIN:
        return Q30_MIN
    return v


class ClipCounter:
    def __init__(self):
        self.count = 0

    def __call__(self):
        self.count += 1


def sat_q30(v, clip):
    """Saturation Q2.30 SUR LE CHEMIN FILTRÉ : positionne CLIP (spec 4.5/5.6)."""
    if v > Q30_MAX:
        clip()
        return Q30_MAX
    if v < Q30_MIN:
        clip()
        return Q30_MIN
    return v


def mul_q30(a, b, clip):
    """Multiplication Q2.30 (spec 5.6 figée) : produit étendu, division
    entière par 2^30 (troncature vers zéro), saturation Q2.30 avec CLIP."""
    return sat_q30(div_trunc(a * b, Q30_ONE), clip)


# ---------------------------------------------------------------------- LUT

def _fc(c):
    """Mapping CUTOFF (spec 5.2) : fc(c) = 40 * (12000/40)^(c/127)."""
    return 40.0 * (12000.0 / 40.0) ** (c / 127.0)


def _k(r):
    """Mapping RESONANCE (spec 5.3) : Q(r) = 0.5 + 3.5*r/15, k = 1/Q."""
    return 1.0 / (0.5 + 3.5 * (r / 15.0))


def build_luts_emulator(fs):
    """LUT complète (miroir de at2150_init_luts, machine/audio.c).
    Retourne (a1, a2, a3, k) : a1[c][r], etc."""
    a1 = [[0] * 16 for _ in range(128)]
    a2 = [[0] * 16 for _ in range(128)]
    a3 = [[0] * 16 for _ in range(128)]
    k = [0] * 16
    for r in range(16):
        kk = _k(r)
        k[r] = clamp_q30(llround(kk * Q30_ONE))
        for c in range(128):
            g = math.tan(math.pi * _fc(c) / fs)
            v1 = 1.0 / (1.0 + g * (g + kk))
            v2 = g * v1
            v3 = g * v2
            a1[c][r] = clamp_q30(llround(v1 * Q30_ONE))
            a2[c][r] = clamp_q30(llround(v2 * Q30_ONE))
            a3[c][r] = clamp_q30(llround(v3 * Q30_ONE))
    return a1, a2, a3, k


def build_luts_fpga(fs, enforce_widths=True):
    """LUT PARTIELLE matériau-réaliste (largeurs figées spec 0.3, valides au
    domaine FPGA Fs=2 MHz — à toute autre cadence les largeurs doivent être
    re-mesurées, d'où la vérification à la construction).
    Retourne (delta, g, k) : delta[c][r] = 2^30 - a1 (27 bits),
    g[c] (26 bits), k[r] (33 bits)."""
    delta = [[0] * 16 for _ in range(128)]
    g = [0] * 128
    k = [0] * 16
    for r in range(16):
        kv = clamp_q30(llround(_k(r) * Q30_ONE))
        if enforce_widths and not fits_signed(kv, W_K):
            raise ValueError(f'k[{r}]={kv} hors largeur {W_K} bits (Fs={fs})')
        k[r] = kv
    for c in range(128):
        gv = clamp_q30(llround(math.tan(math.pi * _fc(c) / fs) * Q30_ONE))
        if enforce_widths and not fits_signed(gv, W_G):
            raise ValueError(f'g[{c}]={gv} hors largeur {W_G} bits (Fs={fs})')
        g[c] = gv
        for r in range(16):
            kk = _k(r)
            gg = math.tan(math.pi * _fc(c) / fs)
            a1f = 1.0 / (1.0 + gg * (gg + kk))
            a1 = clamp_q30(llround(a1f * Q30_ONE))
            d = Q30_ONE - a1          # delta = 2^30 - a1 (exact, entier)
            if enforce_widths and not fits_signed(d, W_A1_DELTA):
                raise ValueError(f'delta[{c}][{r}]={d} hors largeur '
                                 f'{W_A1_DELTA} bits (Fs={fs})')
            delta[c][r] = d
    return delta, g, k


def make_coeff_fn(fs, arith, enforce_widths=True):
    """Retourne coeff(c, r) -> (a1, a2, a3, k) en Q2.30, selon l'arithmétique.

    arith='emulator' : valeurs LUT complète (llround direct).
    arith='fpga'     : a1 = 2^30 - delta ; a2 = (g*a1)>>30 ; a3 = (g*a2)>>30
                       (produits chaînés dans l'ordre du HDL, troncature vers
                       zéro à chaque étape, clamp sans CLIP).
    """
    if arith == ARITH_EMULATOR:
        a1, a2, a3, k = build_luts_emulator(fs)
        def coeff(c, r):
            return a1[c][r], a2[c][r], a3[c][r], k[r]
        return coeff
    if arith == ARITH_FPGA:
        delta, g, k = build_luts_fpga(fs, enforce_widths=enforce_widths)
        cache = {}
        def coeff(c, r):
            key = (c, r)
            if key not in cache:
                a1 = Q30_ONE - delta[c][r]              # décodage delta (additionneur)
                a2 = clamp_q30(div_trunc(g[c] * a1, Q30_ONE))   # produit chaîné 1
                a3 = clamp_q30(div_trunc(g[c] * a2, Q30_ONE))   # produit chaîné 2
                cache[key] = (a1, a2, a3, k[r])
            return cache[key]
        return coeff
    raise ValueError(f'arithmétique inconnue: {arith}')


# --------------------------------------------------------------- filtre (run)

def run_filter(x_seq, mode, cutoff, resonance, volume, fs, arith=ARITH_FPGA,
               mode_seq=None, en_seq=None, cut_seq=None, res_seq=None,
               vol_seq=None, clip=None, enforce_widths=True):
    """Chemin filtré sur une séquence d'entrée x (Q2.30) — miroir de
    ym_render_samples + at2150_process_sample (machine/audio.c).

    x_seq    : entrée Q2.30 (entiers) — convention x = ym16 << 14
    mode     : 0=LP, 1=BP, 2=HP, 3=réservé (-> LP, défaut du switch C)
    mode_seq : optionnel, mode par échantillon (transitions de MODE sans
               reset d'intégrateurs, spec 4.4)
    en_seq   : optionnel, EN par échantillon (défaut EN=1, intégrateurs à
               zéro au départ = transition EN 0->1)
    cut_seq / res_seq / vol_seq : optionnels, CUTOFF / RESONANCE / VOLUME
               par échantillon — capture atomique à la frontière
               (spec 5.8), utilisé pour qualifier les écritures à
               mi-calcul du shadow FPGA (jalon M3.2). Défaut None =
               valeur constante (comportement inchangé).
    enforce_widths : False uniquement pour les mesures informatives hors
               domaine (ex. gap48k) — les largeurs figées sont celles du
               domaine FPGA 2 MHz.
    Retourne (y_seq, clip_count) : y Q2.30 après gain (None = bypass).
    """
    if clip is None:
        clip = ClipCounter()
    coeff = make_coeff_fn(fs, arith, enforce_widths=enforce_widths)
    c0 = cutoff & 0x7f
    r0 = resonance & 0x0f
    g0 = (volume & 0x7f) << 24
    ic1 = ic2 = 0
    prev_en = 0
    out = []
    for i, x in enumerate(x_seq):
        en = 1 if en_seq is None else (en_seq[i] & 1)
        if not en:
            prev_en = 0
            out.append(None)          # bypass strict (spec 3.3)
            continue
        if not prev_en:
            ic1 = ic2 = 0             # transition EN 0->1 (spec 3.4)
            prev_en = 1
        m = mode if mode_seq is None else (mode_seq[i] & 0x03)
        # capture atomique des paramètres à la frontière d'échantillon (5.8)
        c = c0 if cut_seq is None else (cut_seq[i] & 0x7f)
        r = r0 if res_seq is None else (res_seq[i] & 0x0f)
        gain_q30 = g0 if vol_seq is None else ((vol_seq[i] & 0x7f) << 24)
        a1, a2, a3, kk = coeff(c, r)
        v3 = sat_q30(x - ic2, clip)
        v1 = sat_q30(mul_q30(a1, ic1, clip) + mul_q30(a2, v3, clip), clip)
        v2 = sat_q30(ic2 + mul_q30(a2, ic1, clip) + mul_q30(a3, v3, clip), clip)
        ic1 = sat_q30(2 * v1 - ic1, clip)
        ic2 = sat_q30(2 * v2 - ic2, clip)
        if m == 0:
            y = v2
        elif m == 1:
            y = v1
        elif m == 2:
            y = sat_q30(x - mul_q30(kk, v1, clip) - v2, clip)
        else:
            y = v2                    # MODE=11 : défaut du switch C -> LP
        y = mul_q30(y, gain_q30, clip)
        out.append(y)
    return out, clip.count


def output_int16(y_seq):
    """Conversion de sortie (miroir) : out = y >> 14 (décalage arithmétique),
    saturé int16. Retourne (seq int16, nb saturations de sortie)."""
    out = []
    nsat = 0
    for y in y_seq:
        if y is None:
            out.append(None)
            continue
        o = y >> 14                   # Python >> = décalage arithmétique (floor)
        if o > 32767:
            o = 32767
            nsat += 1
        elif o < -32768:
            o = -32768
            nsat += 1
        out.append(o)
    return out, nsat


# ------------------------------------------------------------- selftest / gap

def _captures_emulator(configs):
    """Captures PCM de l'émulateur STonSynth (commande « at2150 cap »)."""
    sys.path.insert(0, os.path.join(STONSYNTH, 'tools'))
    import tempfile
    import test_at2150_q30 as T
    tmp = tempfile.mkdtemp(prefix='at2150_model_')
    commands = [f'at2150 cap {m} {c} {r} {v} {tmp}/{n}.raw'
                for n, (m, c, r, v) in configs.items()]
    def done(text):
        return text.count('Wrote ') >= len(configs)
    text = T.run_config(commands, wait_for=done)
    if text.count('Wrote ') < len(configs):
        raise RuntimeError('captures émulateur incomplètes\n' + text[-2000:])
    return {n: T.read_raw(f'{tmp}/{n}.raw') for n in configs}, T


def selftest48k():
    """Valide l'arithmétique 'emulator' BIT-EXACT contre l'émulateur (0 LSB)."""
    configs = {
        'bypass': ('bypass', 70, 0, 64),
        'hp_r0': ('hp', 70, 0, 64),
        'hp_r1': ('hp', 70, 1, 64),
        'hp_r2': ('hp', 70, 2, 64),
        'lp': ('lp', 70, 12, 64),
        'bp': ('bp', 70, 12, 64),
        'clip': ('bp', 42, 15, 127),
        'lp_vol0': ('lp', 70, 12, 0),
        'hp_vol127': ('hp', 100, 5, 127),
    }
    seq, _T = _captures_emulator(configs)
    x_seq = seq['bypass']
    print(f'bypass : n={len(x_seq)} min={min(x_seq)} max={max(x_seq)}')
    fails = 0
    mode_of = {'lp': 0, 'bp': 1, 'hp': 2}
    for name, (m, c, r, v) in configs.items():
        if m == 'bypass':
            continue
        x_q30 = [s << 14 for s in x_seq]
        y_seq, nclip = run_filter(x_q30, mode_of[m], c, r, v, fs=48000.0,
                                  arith=ARITH_EMULATOR)
        out, nsat = output_int16(y_seq)
        d = max(abs(a - b) for a, b in zip(out, seq[name]))
        ok = (d == 0)
        if not ok:
            fails += 1
        print(f'[{"PASS" if ok else "FAIL"}] {name} (arith emulator, 48 kHz) : '
              f'ecart vs emulateur = {d} LSB (0 exigé) '
              f'[clip chemin={nclip} sortie={nsat}]')
    print()
    if fails:
        print(f'SELFTEST 48k : {fails} echec(s)')
        return 1
    print("SELFTEST 48k : arith 'emulator' BIT-EXACTE contre l'emulateur (0 LSB)")
    return 0


def gap48k():
    """Écart informatif de l'arithmétique 'fpga' (matériau-réaliste) vs
    captures émulateur à 48 kHz — documente l'écart assumé entre la
    plateforme de développement (émulateur inchangé, LUT complète) et la
    référence de l'instrument (modèle matériau-réaliste)."""
    configs = {
        'bypass': ('bypass', 70, 0, 64),
        'hp_r0': ('hp', 70, 0, 64),
        'hp_r1': ('hp', 70, 1, 64),
        'hp_r2': ('hp', 70, 2, 64),
        'lp': ('lp', 70, 12, 64),
        'bp': ('bp', 70, 12, 64),
        'clip': ('bp', 42, 15, 127),
        'hp_vol127': ('hp', 100, 5, 127),
    }
    seq, _T = _captures_emulator(configs)
    x_seq = seq['bypass']
    mode_of = {'lp': 0, 'bp': 1, 'hp': 2}
    worst = 0
    for name, (m, c, r, v) in configs.items():
        if m == 'bypass':
            continue
        x_q30 = [s << 14 for s in x_seq]
        y_seq, _ = run_filter(x_q30, mode_of[m], c, r, v, fs=48000.0,
                              arith=ARITH_FPGA, enforce_widths=False)
        out, _ = output_int16(y_seq)
        d = max(abs(a - b) for a, b in zip(out, seq[name]))
        worst = max(worst, d)
        print(f'  {name} : ecart arith fpga vs emulateur (48 kHz) = {d} LSB int16')
    print(f'Gap 48k : pire ecart = {worst} LSB int16 (informatif — l emulateur '
          'reste la plateforme de developpement, le set 2 MHz est la reference '
          'de l instrument)')
    return 0


# ------------------------------------------------------------- lut-hex (FPGA)

def emit_lut_hex(outdir, fs, arith=ARITH_FPGA):
    """Émet les LUT en fichiers hex ($readmemh) pour le FPGA + rapport."""
    os.makedirs(outdir, exist_ok=True)
    if arith != ARITH_FPGA:
        raise ValueError('emit_lut_hex ne concerne que l arith fpga (LUT partielle)')
    delta, g, k = build_luts_fpga(fs)

    def emit(name, vals, w):
        flat = [v for row in vals for v in row] if isinstance(vals[0], list) else list(vals)
        with open(os.path.join(outdir, name), 'w') as f:
            for v in flat:
                f.write(('%0*x\n' % ((w + 3) // 4, v & ((1 << w) - 1))))
        return len(flat)

    n1 = emit('a1delta.hex', delta, W_A1_DELTA)
    ng = emit('g.hex', g, W_G)
    nk = emit('k.hex', k, W_K)
    total = n1 * W_A1_DELTA + ng * W_G + nk * W_K
    m9k = -(-total // 8192)
    lines = [
        f'AT2150A LUT partielle matériau-réaliste, Fs={fs} Hz (spec 0.3)',
        f'a1delta: {n1} entrees x {W_A1_DELTA} bits (delta = 2^30 - a1, index = c*16 + r)',
        f'g:       {ng} entrees x {W_G} bits (index = c)',
        f'k:       {nk} entrees x {W_K} bits (index = r)',
        f'total {total} bits = {total/1024:.1f} Kbit ≈ {m9k} M9K (8192 bits)',
        'decodage HDL : a1 = 2^30 - delta ; a2 = (g*a1)>>30 ; a3 = (g*a2)>>30',
        '  (produits chaines dans cet ordre, troncature vers zero, clamp sans CLIP)',
    ]
    text = '\n'.join(lines) + '\n'
    with open(os.path.join(outdir, 'LUT-REPORT.txt'), 'w') as f:
        f.write(text)
    print(text)
    return 0


def main():
    args = sys.argv[1:]
    fs = 2000000.0
    arith = ARITH_FPGA
    if '--fs' in args:
        fs = float(args[args.index('--fs') + 1])
    if '--arith' in args:
        arith = args[args.index('--arith') + 1]
    if '--selftest48k' in args:
        return selftest48k()
    if '--gap48k' in args:
        return gap48k()
    if '--lut-hex' in args:
        outdir = args[args.index('--lut-hex') + 1]
        return emit_lut_hex(outdir, fs, arith)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main())
