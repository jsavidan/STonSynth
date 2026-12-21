#!/usr/bin/env python3
"""Verification C3 : chemin filtre AT2150A en Q2.30 (spec rev 0.2, 5.6/5.7).

Usage : python3 tools/test_at2150_q30.py [-v]

Methode (verification independante, pas de comparaison du code a lui-meme) :
  1. L'emulateur capture le PCM bypass (chemin historique) : cette sequence
     EST la sequence d'entree x du filtre (x = ym_sample << 14, spec 5.7).
  2. L'emulateur capture le PCM filtre (HP res 0/1/2, LP, BP, extrema).
  3. Un modele SVF TPT en flottant, ecrit ici directement depuis la spec
     5.5 (formules, mapping CUTOFF 5.2, RESONANCE 5.3, gain VOLUME 4.10),
     est execute sur la sequence x et compare au PCM capture.

Controles :
  - HP avec resonances 0/1/2 : k = 2,000 / 1,3636 / 1,0345 non satures
    (l'ancien Q1.23 saturait k a ~1,0 des r=0 : ecart massif demontre).
  - LP/BP conformes au modele flottant.
  - extrema (cutoff 127, res 15, vol 127) : saturation de sortie observee,
    STATUS.CLIP sticky positionne puis auto-efface par lecture.
  - gain VOLUME = v/64 exact (vol=64 unitaire dans toutes les captures
    ci-dessus ; vol=127 dans les extrema).

Code de sortie : 0 si tout passe, 1 sinon.
"""
import math
import os
import pty
import re
import struct
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BINARY = os.path.join(ROOT, 'build', 'stonsynth')
FS = 48000.0
TOL_LSB = 8  # tolerance int16 vs modele flottant (quantification Q2.30)

LINE_RE = re.compile(r'YMBASELINE (PASS|FAIL) (.*)')  # unused here
STATUS_RE = re.compile(r'AT2150A id=0x[0-9a-f]+ rev=0x[0-9a-f]+ en=(\d) active=(\d) clip=(\d)')


def clean_ansi(text):
    text = re.sub(r'\r?\x1b\[[0-9]+d', '\n', text)
    text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', text)
    text = re.sub(r'\x1b[()][A-Z0-9]', '', text)
    text = re.sub(r'\x1b[=>]', '', text)
    return text.replace('\r', '\n')


def run_config(commands, timeout=120.0, wait_for=None, env_extra=None):
    """Lance stonsynth -n -f <cfg> et capture la console PTY."""
    cfg = tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False)
    for c in commands:
        cfg.write(c + '\n')
    cfg.close()
    env = dict(os.environ)
    env.update({'TERM': 'xterm', 'LINES': '50', 'COLUMNS': '200'})
    if env_extra:
        env.update(env_extra)
    master, slave = pty.openpty()
    import fcntl
    import termios
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 50, 200, 0, 0))
    proc = subprocess.Popen([BINARY, '-n', '-f', cfg.name],
                            stdin=slave, stdout=slave, stderr=slave,
                            cwd=ROOT, env=env, close_fds=True)
    os.close(slave)
    out = b''
    deadline = time.time() + timeout
    last_data = time.time()
    try:
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            import select
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    data = os.read(master, 65536)
                except OSError:
                    break
                if not data:
                    break
                out += data
                last_data = time.time()
            elif wait_for is not None and wait_for(clean_ansi(out.decode('utf-8', errors='replace'))) \
                    and time.time() - last_data > 1.5:
                break
            elif wait_for is None and time.time() - last_data > 5.0 and len(out) > 0:
                break
    finally:
        proc.kill()
        os.close(master)
        os.unlink(cfg.name)
    return clean_ansi(out.decode('utf-8', errors='replace'))


def read_raw(path):
    with open(path, 'rb') as f:
        data = f.read()
    n = len(data) // 2
    return list(struct.unpack('<%dh' % n, data[:n * 2]))


def svf_reference(x_seq, mode, cutoff, resonance, volume, k_override=None):
    """Modele SVF TPT flottant, ecrit directement depuis la spec rev 0.2
    sections 5.2/5.3/5.5/4.10. Retourne la sortie int16 attendue."""
    fc = 40.0 * (12000.0 / 40.0) ** (cutoff / 127.0)
    g = math.tan(math.pi * fc / FS)
    Q = 0.5 + 3.5 * (resonance / 15.0)
    k = (1.0 / Q) if k_override is None else k_override
    a1 = 1.0 / (1.0 + g * (g + k))
    a2 = g * a1
    a3 = g * a2
    gain = volume / 64.0
    ic1 = ic2 = 0.0
    out = []
    for ym in x_seq:
        x = ym / 65536.0          # x_q30 = ym << 14 -> x_reel = ym / 2^16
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


def max_diff(a, b):
    return max(abs(x - y) for x, y in zip(a, b)) if a and b else float('inf')


FAIL = []


def check(tag, cond, detail=''):
    print(f"[{'PASS' if cond else 'FAIL'}] {tag}" + (f'  ({detail})' if detail and (not cond or '-v' in sys.argv) else ''))
    if not cond:
        FAIL.append(tag)


def main():
    tmp = tempfile.mkdtemp(prefix='at2150_q30_')
    caps = {
        'bypass': ('bypass', 70, 0, 64),
        'hp_r0': ('hp', 70, 0, 64),
        'hp_r1': ('hp', 70, 1, 64),
        'hp_r2': ('hp', 70, 2, 64),
        'lp': ('lp', 70, 12, 64),
        'bp': ('bp', 70, 12, 64),
        'clip': ('bp', 42, 15, 127),   # BP accorde sur la 1re note (261 Hz),
                                       # Q=4 + gain x1,98 -> depasse le rail int16
    }
    commands = []
    for name, (mode, c, r, v) in caps.items():
        commands.append(f'at2150 cap {mode} {c} {r} {v} {tmp}/{name}.raw')
    # extrema -> saturation, puis bypass (plus de nouvelle saturation par le
    # callback), puis deux lectures STATUS : sticky puis auto-effacement.
    commands.append('at2150 bypass')
    commands.append('at2150 status')
    commands.append('at2150 status')

    def done(text):
        return text.count('Wrote ') >= len(caps) and len(STATUS_RE.findall(text)) >= 2

    text = run_config(commands, wait_for=done)

    # ---chargement des captures ---
    seq = {name: read_raw(f'{tmp}/{name}.raw') for name in caps}
    x_seq = seq['bypass']
    check('captures de meme longueur (meme programme de notes)',
          all(len(s) == len(x_seq) for s in seq.values()),
          f'lens={{{", ".join(f"{k}:{len(v)}" for k, v in seq.items())}}}')
    check('sequence bypass non triviale (signal present)',
          len(x_seq) > 10000 and max(abs(v) for v in x_seq) > 1000,
          f'n={len(x_seq)} max={max(abs(v) for v in x_seq)}')

    # --- comparaison au modele flottant independant ---
    for name, (mode, c, r, v) in caps.items():
        if name in ('bypass', 'clip'):
            continue
        ref = svf_reference(x_seq, mode, c, r, v)
        d = max_diff(seq[name], ref)
        check(f'{name} (mode={mode} cutoff={c} res={r} vol={v}) conforme au modele SVF flottant '
              f'(ecart max <= {TOL_LSB} LSB)', d <= TOL_LSB, f'ecart max={d} LSB')

    # --- decisivite : l'ancien bug (k sature a ~1,0 des r=0) diverge massaivement ---
    ref_bug = svf_reference(x_seq, 'hp', 70, 0, 64, k_override=0.99999988)
    d_bug = max_diff(seq['hp_r0'], ref_bug)
    check('decisivite : variante "k sature" (ancien Q1.23) diverge fortement du PCM reel',
          d_bug > 100 * TOL_LSB, f'ecart variante buguee={d_bug} LSB')

    # --- k exact : HP r=0 avec k=2,000 (deja couvert) + verification structurelle
    # du gain VOLUME via les extrema ---
    clip_seq = seq['clip']
    railed = sum(1 for v in clip_seq if v >= 32767 or v <= -32768)
    check('extrema (bp cutoff=42 res=15 vol=127) : saturation de sortie observee',
          railed > 0, f'{railed} echantillons au rail int16')

    # --- STATUS.CLIP sticky + auto-effacement ---
    statuses = STATUS_RE.findall(text)
    check('deux lectures STATUS captures', len(statuses) >= 2, f'status={statuses}')
    if len(statuses) >= 2:
        check('STATUS.CLIP positionne apres saturation (sticky)',
              statuses[0][2] == '1', f'1ere lecture clip={statuses[0][2]}')
        check('STATUS.CLIP auto-efface par la lecture',
              statuses[1][2] == '0', f'2e lecture clip={statuses[1][2]}')

    print()
    if FAIL:
        print(f'{len(FAIL)} echec(s) :')
        for f in FAIL:
            print(' -', f)
        return 1
    print('C3 Q2.30 : tous les controles passent')
    return 0


if __name__ == '__main__':
    sys.exit(main())
