#!/usr/bin/env python3
"""Test de la baseline YM2149 normative (spec AT2150A rev 0.2, section 3.6).

Usage : python3 tools/test_ym_baseline.py [-v]

Lance l'emulateur avec la commande shell « ymbaseline » (test deterministe
dans machine/audio.c : pas d'horloge 250 kHz avances a la main, sans device
audio SDL) et verifie les lignes « YMBASELINE PASS|FAIL » produites :

  - divideur tone   : fT = fMaster/(16*TP)  (bascules aux pas TP, 2*TP, ...)
  - divideur bruit  : fN = fMaster/(16*NP)  (LFSR tous les 2*NP pas, inchange)
  - divideur env.   : fE = fMaster/(256*EP) (1 pas tous les EP pas, 32 pas/cycle)
  - les 16 formes d'enveloppe comparees a un modele de reference independant
    (formes fermees derivees de la table normative de la spec 3.6), dont les
    formes 0x4-0x7 (montee unique puis maintien au niveau max).

Code de sortie : 0 si tout passe, 1 sinon.
"""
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

LINE_RE = re.compile(r'YMBASELINE (PASS|FAIL) (.*)')
DONE_RE = re.compile(r'YMBASELINE DONE (\d+)/(\d+)')

# Nombre de controles attendus : 5 divideurs + 16 formes d'enveloppe.
EXPECTED_CHECKS = 21


def run_baseline(timeout=60.0):
    """Lance stonsynth -n -f <cfg> avec « ymbaseline », capture la sortie PTY."""
    cfg = tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False)
    cfg.write('ymbaseline\n')
    cfg.close()
    env = dict(os.environ)
    env.update({'TERM': 'xterm', 'LINES': '50', 'COLUMNS': '160'})
    master, slave = pty.openpty()
    import fcntl
    import termios
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 50, 160, 0, 0))
    proc = subprocess.Popen([BINARY, '-n', '-f', cfg.name],
                            stdin=slave, stdout=slave, stderr=slave,
                            cwd=ROOT, env=env, close_fds=True)
    os.close(slave)
    out = b''
    deadline = time.time() + timeout
    done_seen_at = None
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
                if done_seen_at is None and b'YMBASELINE DONE' in out:
                    done_seen_at = time.time()
            elif done_seen_at is not None and time.time() - last_data > 1.5:
                # ligne DONE complete dessinee, plus rien n'arrive
                break
    finally:
        proc.kill()
        os.close(master)
        os.unlink(cfg.name)
    return out.decode('utf-8', errors='replace')


def clean_ansi(text):
    """Normalise le flux console de l'emulateur : chaque déplacement de
    curseur vertical marque une nouvelle ligne, le reste des sequences
    ANSI est retire."""
    text = re.sub(r'\r?\x1b\[[0-9]+d', '\n', text)       # position verticale
    text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', text)   # autres CSI
    text = re.sub(r'\x1b[()][A-Z0-9]', '', text)         # jeux de caractere
    text = re.sub(r'\x1b[=>]', '', text)                 # keypad modes
    return text.replace('\r', '\n')


def main():
    verbose = '-v' in sys.argv
    text = clean_ansi(run_baseline())
    results = []
    for line in text.split('\n'):
        m = LINE_RE.search(line)
        if m:
            results.append((m.group(1), m.group(2).strip()))
    squashed = re.sub(r'\s+', '', text)
    done = re.search(r'YMBASELINEDONE(\d+)/(\d+)', squashed)
    failures = [tag for status, tag in results if status == 'FAIL']

    for status, tag in results:
        if verbose or status == 'FAIL':
            print(f'[{status}] {tag}')

    ok = True
    if not done:
        print('[FAIL] ligne "YMBASELINE DONE" absente (l\'emulateur a-t-il demarre ?)')
        ok = False
    else:
        passed, total = int(done.group(1)), int(done.group(2))
        print(f'YMBASELINE DONE {passed}/{total}')
        if total != EXPECTED_CHECKS:
            print(f'[FAIL] {total} controles executes, {EXPECTED_CHECKS} attendus')
            ok = False
        if passed != total:
            ok = False
    if failures:
        print(f'[FAIL] {len(failures)} echec(s) :')
        for f in failures:
            print('  -', f)
        ok = False
    if len(results) != EXPECTED_CHECKS:
        print(f'[FAIL] {len(results)} lignes PASS/FAIL lues, {EXPECTED_CHECKS} attendues')
        ok = False

    print('baseline YM2149 : OK' if ok else 'baseline YM2149 : ECHECS')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
