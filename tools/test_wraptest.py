#!/usr/bin/env python3
"""Test du mini-TOS wraptest (spec AT2150A rev 0.2 section 3.1, decision 1) :
le selecteur ecrit sur $FF8800 est decode sur 4 bits TOUJOURS — le selecteur
16 alias le registre YM 0 en LECTURE et en ECRITURE, que l'AT2150A soit
present ou non, et aucun registre AT2150 n'est accessible via $FF8800/$FF8802.

Methode :
  1. regenere wraptest.tos via le generateur versionne build_tos_tests.py ;
  2. execute le binaire sous EmuTOS avec « at2150 present on » puis « off » ;
  3. verifie le code resultat ecrit par le programme dans le registre YM 14
     (trace STONSYNTH_YM_TRACE, ligne 'W 14 <code>' — la console GEMDOS
     n'atteint pas le PTY en mode headless) : 0x50 = PASS dans les DEUX cas ;
  4. verifie que les traces d'ecritures YM ($FF8802) sont IDENTIQUES
     present on/off et qu'AUCUNE ecriture n'atteint la fenetre MMIO
     $FF8900 (aucune ligne 'M' dans la trace).

Usage : python3 tools/test_wraptest.py
Code de sortie : 0 si tout passe, 1 sinon.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))

from test_at2150_q30 import run_config

FAIL = []


def check(tag, cond, detail=''):
    print(f"[{'PASS' if cond else 'FAIL'}] {tag}" + (f'  ({detail})' if detail else ''))
    if not cond:
        FAIL.append(tag)
    return cond


def main():
    # 1. regenere les TOS de test (generateur versionne)
    r = subprocess.run([sys.executable, str(ROOT / 'build_tos_tests.py')],
                       cwd=ROOT, capture_output=True, text=True)
    check('build_tos_tests.py regenere wraptest.tos',
          r.returncode == 0 and (ROOT / 'wraptest.tos').exists(),
          (r.stdout.strip().splitlines() or [r.stderr.strip()])[-1])

    # 2./3. execute present on puis off
    traces = {}
    for present in ('on', 'off'):
        tmp = tempfile.mkdtemp(prefix=f'wraptest_{present}_')
        trace = Path(tmp) / 'ym.trace'
        commands = [
            f'at2150 present {present}',
            'loadtos data/emutos2.img',
            'loadprg wraptest.tos',
        ]

        def done(t, trace=trace):
            return trace.exists() and 'W 14 ' in trace.read_text()

        text = run_config(commands, wait_for=done, timeout=90.0,
                          env_extra={'STONSYNTH_YM_TRACE': str(trace)})
        check(f'present {present} : loadprg wraptest.tos demarre',
              'starting 68000' in text)
        lines = trace.read_text().splitlines() if trace.exists() else []
        results = [l for l in lines if l.startswith('W 14 ')]
        check(f'present {present} : code resultat PASS (W 14 80)',
              bool(results) and results[-1] == 'W 14 80',
              f'dernier code={results[-1] if results else None}')
        check(f'present {present} : aucun code echec (W 14 241/242/243)',
              not any(l in ('W 14 241', 'W 14 242', 'W 14 243') for l in lines))
        traces[present] = trace.read_text() if trace.exists() else ''

    # 4. traces identiques et sans ecriture MMIO
    check('traces YM ($FF8802) identiques present on/off',
          traces['on'] == traces['off'] and traces['on'] != '')
    for present in ('on', 'off'):
        lines = traces[present].splitlines()
        check(f'present {present} : aucune ecriture MMIO $FF8900 (trace M)',
              not any(l.startswith('M ') for l in lines),
              f'{sum(1 for l in lines if l.startswith("M "))} ligne(s) M')
        check(f'present {present} : ecritures wrap tracees (W 0 90 / W 16 165)',
              'W 0 90' in lines and 'W 16 165' in lines)

    print()
    if FAIL:
        print(f'{len(FAIL)} echec(s) :')
        for f in FAIL:
            print(' -', f)
        return 1
    print('wraptest : tous les controles passent')
    return 0


if __name__ == '__main__':
    sys.exit(main())
