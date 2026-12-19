#!/usr/bin/env python3
"""Test end-to-end de MIDISYN.ST sous Hatari headless (cœur ST historique).

Usage : python3 tools/test_midisyn_hatari.py [image.st]
Defaut : MIDISYN.ST a la racine du repo.

Chemins configurables par variables d'environnement :
  HATARI   : binaire Hatari (defaut /opt/homebrew/bin/hatari)
  EMUTOS   : image TOS EmuTOS 192K (defaut /tmp/midisyn_disk/emutos-192k-1.4/etos192uk.img)
  HATARI_HOME : HOME isole pour Hatari (defaut <tmp>/nohome) — evite que
                ~/.hatari.cfg n'insere d'autres disques / GEMDOS HD.

Verifie : auto-boot AUTO/*.PRG, Super(0), sentinelle d'init, Note On/Off
mono, unison parfait (CC102), Note Off atomique, detune 50 cents (CC103),
0 bus error. Necessite Hatari + un TOS EmuTOS 192K (--machine st).
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HATARI = os.environ.get('HATARI', '/opt/homebrew/bin/hatari')
EMUTOS = os.environ.get('EMUTOS', '/tmp/midisyn_disk/emutos-192k-1.4/etos192uk.img')

# Sequence MIDI envoyee (canal 1) :
#   Note On 60 -> Note Off 60 -> CC102=127 (unison) -> Note On 60 -> Note Off 60
#   -> CC103=127 (detune 50c) -> Note On 62 -> Note Off 62
MIDI_SEQ = [
    (bytes([0x90, 0x3C, 0x64]), 'Note On 60 (mono)'),
    (bytes([0x80, 0x3C, 0x40]), 'Note Off 60'),
    (bytes([0xB0, 0x66, 0x7F]), 'CC102=127 (unison on)'),
    (bytes([0x90, 0x3C, 0x64]), 'Note On 60 (unison)'),
    (bytes([0x80, 0x3C, 0x40]), 'Note Off 60 (atomique)'),
    (bytes([0xB0, 0x67, 0x7F]), 'CC103=127 (detune 50c)'),
    (bytes([0x90, 0x3E, 0x64]), 'Note On 62 (detune)'),
    (bytes([0x80, 0x3E, 0x40]), 'Note Off 62'),
]


def main():
    image = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / 'MIDISYN.ST'
    if not Path(HATARI).exists():
        sys.exit(f'Hatari introuvable : {HATARI} (variable HATARI)')
    if not Path(EMUTOS).exists():
        sys.exit(f'TOS EmuTOS introuvable : {EMUTOS} (variable EMUTOS)')

    work = Path(tempfile.mkdtemp(prefix='midisyn_hatari_'))
    nohome = Path(os.environ.get('HATARI_HOME', str(work / 'nohome')))
    nohome.mkdir(parents=True, exist_ok=True)
    fifo = work / 'midi.fifo'
    trace = work / 'trace.txt'
    log = work / 'hatari.log'
    midiout = work / 'midi_out.raw'
    os.mkfifo(fifo)

    env = dict(os.environ,
               HOME=str(nohome),
               SDL_VIDEODRIVER='dummy',
               SDL_AUDIODRIVER='dummy')
    args = [HATARI, '--machine', 'st', '--tos', EMUTOS,
            '--disk-a', str(image),
            '--midi-in', str(fifo), '--midi-out', str(midiout),
            '--trace', 'psg_write,gemdos', '--trace-file', str(trace),
            '--sound', 'off', '--fastfdc', 'on', '--fast-boot', 'on',
            '--alert-level', 'fatal',
            '--log-file', str(log), '--log-level', 'info']

    # Ouvrir le FIFO en lecture/ecriture AVANT de lancer Hatari pour que
    # son fopen("rb") reussisse (sinon le MIDI est desactive). Les DEUX
    # flags --midi-in et --midi-out sont requis : le midi-out par defaut
    # compile (/dev/snd/midiC1D0) n'existe pas sur macOS et son echec
    # desactive TOUT le MIDI.
    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    proc = subprocess.Popen(args, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(5)  # boot EmuTOS + auto-demarrage MIDISYN
        for data, label in MIDI_SEQ:
            os.write(fd, data)
            print(f'  midi -> {label}')
            time.sleep(1.5)
        time.sleep(2)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        os.close(fd)

    raw = trace.read_text(errors='replace') if trace.exists() else ''
    logtxt = log.read_text(errors='replace') if log.exists() else ''

    # --- evenements YM (hors port A reg 0xe, bruit du driver disquette) ---
    events = []  # (reg, val)
    sentinel = False
    super0 = False
    pexec = False
    for line in raw.splitlines():
        if 'ym write data' in line:
            reg = int(line.split('reg=0x')[1].split(' ')[0], 16)
            val = int(line.split('val=0x')[1].split(' ')[0], 16)
            if reg == 0x0 and val == 0xA5:
                sentinel = True
            if reg != 0xE:
                events.append((reg, val))
        elif 'GEMDOS 0x20 Super(0x0)' in line:
            super0 = True
        elif 'Pexec(0, "\\AUTO\\MIDISYN.PRG"' in line:
            pexec = True

    # On ne garde que ce qui suit l'init (reg7=0xf8 = fin d'initialisation)
    try:
        start = next(i for i, (r, v) in enumerate(events) if r == 0x7 and v == 0xF8)
        seq = events[start + 1:]
    except StopIteration:
        seq = []
        print('ECHEC: init (reg7=0xf8) introuvable')

    def trouve_sous_sequence(pattern, debut=0):
        """Retourne l'index de fin du pattern dans seq, ou -1."""
        for i in range(debut, len(seq) - len(pattern) + 1):
            if seq[i:i + len(pattern)] == pattern:
                return i + len(pattern)
        return -1

    checks = []
    checks.append(('auto-boot Pexec AUTO/MIDISYN.PRG', pexec))
    checks.append(('Super(0) au demarrage', super0))
    checks.append(('sentinelle init reg0=0xA5', sentinel))

    pos = 0
    # Note On 60 mono : periode 478 = 0x1DE sur voix A seule, vol 15
    pos = trouve_sous_sequence([(0x0, 0xDE), (0x1, 0x01), (0x8, 0x0F)], pos)
    checks.append(('Note On 60 mono : reg0/1=0x1DE, reg8=0x0F', pos > 0))
    # Note Off : reg8=0
    pos = trouve_sous_sequence([(0x8, 0x00)], pos)
    checks.append(('Note Off 60 : reg8=0', pos > 0))
    # Unison : voix A + voix B meme periode 478, vols 8 et 9
    pos = trouve_sous_sequence([(0x0, 0xDE), (0x1, 0x01), (0x8, 0x0F),
                                (0x2, 0xDE), (0x3, 0x01), (0x9, 0x0F)], pos)
    checks.append(('Unison CC102 : voix A+B periode 478 (0x1DE), vols 15+15', pos > 0))
    # Note Off atomique : reg8=0 ET reg9=0
    pos = trouve_sous_sequence([(0x8, 0x00), (0x9, 0x00)], pos)
    checks.append(('Note Off atomique : reg8=0 et reg9=0', pos > 0))
    # Detune 50c sur note 62 : A=426 (0x1AA), B=438 (0x1B6)
    pos = trouve_sous_sequence([(0x0, 0xAA), (0x1, 0x01), (0x8, 0x0F),
                                (0x2, 0xB6), (0x3, 0x01), (0x9, 0x0F)], pos)
    detune_ok = pos > 0
    if detune_ok:
        ratio = 438 / 426
        attendu = 2 ** (50 / 1200)
        detune_ok = abs(ratio - attendu) < 0.002
    checks.append(('Detune CC103 : note 62 -> 426 et 438 (~50 cents)', detune_ok))
    # Note Off final : plus aucune voix
    pos = trouve_sous_sequence([(0x8, 0x00), (0x9, 0x00)], pos)
    checks.append(('Note Off 62 : reg8=0 et reg9=0', pos > 0))

    bus = any(m in (raw + logtxt).lower()
              for m in ('bus error', 'address error', 'exception'))
    checks.append(('0 bus error / exception', not bus))

    print()
    nb_ok = 0
    for label, ok in checks:
        print(f'  [{"PASS" if ok else "FAIL"}] {label}')
        nb_ok += ok
    print(f'\n{nb_ok}/{len(checks)} checks PASS')
    print(f'(trace et log conserves dans {work})')
    sys.exit(0 if nb_ok == len(checks) else 1)


if __name__ == '__main__':
    main()
