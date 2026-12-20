#!/usr/bin/env python3
"""Pilotage déterministe de STonSynth pour les tests MIDISYN.

L.console interactive de l'émulateur n'est PAS utilisée : son entrée n'est
scrutée que par rafales pendant que le CPU tourne (rythme de synchronisation
du temps émulé, vtime.c), ce qui rend le pilotage scripté erratique.

Mécanisme utilisé (infrastructure de test de l'émulateur, activée par
variables d'environnement) :

- **STONSYNTH_MIDI_FIFO=<fifo>** : un thread lit les octets MIDI bruts dans
  ce tube nommé et les pousse dans le ring buffer (machine/midi.c). Les
  tests écrivent les octets MIDI directement dans le FIFO.
- **STONSYNTH_YM_TRACE=<fichier>** : chaque écriture $FF8802 ajoute une
  ligne « W <select> <valeur> » (machine/audio.c), fflushée immédiatement ;
  chaque écriture dans la fenêtre MMIO AT2150 $FF8900-$FF8913 ajoute une
  ligne « M <offset> <valeur> » (même fichier). Les tests relisent ce
  fichier pour vérifier les écritures de registres faites par le programme
  68000, dans l'ordre.
- **-f <config>** : les commandes de démarrage (loadtos, loadprg, éventuels
  « at2150 present off ») sont exécutées au lancement, avant la boucle
  d'événements. Aucun input interactif n'est nécessaire ensuite.

Synchronisation : après l'envoi d'octets MIDI, le 68K les consomme sur ses
prochains polls ACIA (quasi instantané) ; on attend `settle` secondes avant
de lire la trace. Le démarrage est synchronisé sur l'écriture du mixeur
(dernière écriture d'init du programme).

Usage type :
    with StonSynth() as st:
        st.note_on(60)
        st.cc(102, 127)
        st.note_on(64)
        regs = st.ym_state()          # {'perA':..., 'volA':..., ...}
        writes = st.trace_writes()    # historique ordonné (select, valeur)
"""
import os
import pty
import re
import struct
import subprocess
import tempfile
import threading
import time

try:
    import fcntl
    import termios
except ImportError:
    fcntl = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TRACE_RE = re.compile(r'^W (\d+) (\d+)$')
MMIO_RE = re.compile(r'^M (\d+) (\d+)$')


class StonSynth:
    def __init__(self, program='MIDISYN.TOS', pre_commands=(), settle=0.2,
                 binary=None, startup_timeout=15.0):
        assert fcntl is not None, 'PTY requis (Unix)'
        self.settle = settle
        self.tmpdir = tempfile.mkdtemp(prefix='stonsynth_test_')
        self.fifo = os.path.join(self.tmpdir, 'midi.fifo')
        self.trace_path = os.path.join(self.tmpdir, 'ym.trace')
        self.config_path = os.path.join(self.tmpdir, 'boot.txt')
        os.mkfifo(self.fifo)
        with open(self.config_path, 'w') as f:
            for cmd in pre_commands:
                f.write(cmd + '\n')
            f.write('loadtos data/emutos2.img\n')
            f.write('loadprg %s\n' % program)

        env = dict(os.environ)
        env.update({
            'TERM': 'xterm', 'LINES': '50', 'COLUMNS': '160',
            'STONSYNTH_MIDI_FIFO': self.fifo,
            'STONSYNTH_YM_TRACE': self.trace_path,
        })
        self._master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 50, 160, 0, 0))
        self.proc = subprocess.Popen(
            [binary or os.path.join(ROOT, 'build', 'stonsynth'), '-n', '-f', self.config_path],
            stdin=slave, stdout=slave, stderr=slave,
            cwd=ROOT, env=env, close_fds=True)
        os.close(slave)
        self._drain_stop = False
        self._drain_thread = threading.Thread(target=self._drain, daemon=True)
        self._drain_thread.start()

        # Ouvre le writer du FIFO (bloque jusqu'à ce que le thread lecteur
        # de l'émulateur ait ouvert l'autre bout, dès init_midi()).
        self._fd = None
        deadline = time.time() + startup_timeout
        while time.time() < deadline:
            try:
                self._fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
                break
            except OSError:
                time.sleep(0.1)
        if self._fd is None:
            self.close()
            raise RuntimeError('impossible d\'ouvrir le FIFO MIDI')

        # Synchronisation de démarrage : la dernière écriture d'init du
        # programme est le mixeur (registre 7).
        deadline = time.time() + startup_timeout
        while time.time() < deadline:
            if any(sel == 7 for sel, _ in self.trace_writes()):
                break
            if self.proc.poll() is not None:
                raise RuntimeError('l\'émulateur s\'est terminé au démarrage')
            time.sleep(0.1)
        else:
            self.close()
            raise RuntimeError('démarrage : pas d\'écriture mixeur dans la trace')
        # Les tout premiers octets MIDI envoyés trop tôt après l'init sont
        # perdus (état de l'ACIA juste après son master reset) : on laisse
        # le programme atteindre sa boucle de poll en temps réel.
        self.sleep(1.0)

    # -- bas niveau ------------------------------------------------------
    def _drain(self):
        while not self._drain_stop:
            try:
                data = os.read(self._master, 65536)
                if not data:
                    break
            except OSError:
                break

    def sleep(self, seconds):
        time.sleep(seconds)

    def midi(self, *bytes_, settle=None, inter_byte=0.004):
        """Envoie des octets MIDI bruts dans le FIFO, octet par octet.

        L'ACIA 6850 emulee n'a qu'UN registre de reception (rdr) : si le
        CPU ne lit pas assez vite (echo console GEMDOS pendant le traitement
        d'un message), l'octet suivant l'ecrase (overrun). Le vrai 6850 a un
        buffer de 2 octets. On pace donc les octets (4 ms par defaut, bien
        plus lent que le MIDI reel a 320 us/octet) pour laisser le CPU vider
        rdr entre deux octets."""
        for b in bytes_:
            os.write(self._fd, bytes([b & 0xFF]))
            if inter_byte:
                self.sleep(inter_byte)
        self.sleep(self.settle if settle is None else settle)

    def note_on(self, note, vel=100, ch=0, settle=None):
        self.midi(0x90 | (ch & 0x0F), note & 0x7F, vel & 0x7F, settle=settle)

    def note_off(self, note, vel=64, ch=0, settle=None):
        self.midi(0x80 | (ch & 0x0F), note & 0x7F, vel & 0x7F, settle=settle)

    def cc(self, num, val, ch=0, settle=None):
        self.midi(0xB0 | (ch & 0x0F), num & 0x7F, val & 0x7F, settle=settle)

    # -- observation ------------------------------------------------------
    def trace_writes(self):
        """Historique ordonné des écritures PSG : liste de (select, valeur)."""
        result = []
        try:
            with open(self.trace_path, 'r', errors='replace') as f:
                for line in f:
                    m = TRACE_RE.match(line.strip())
                    if m:
                        result.append((int(m.group(1)), int(m.group(2))))
        except FileNotFoundError:
            pass
        return result

    def trace_mark(self):
        """Nombre d'écritures déjà tracées (pour diff er les phases)."""
        return len(self.trace_writes())

    def writes_since(self, mark):
        return self.trace_writes()[mark:]

    def mmio_writes(self):
        """Historique ordonné des écritures dans la fenêtre MMIO AT2150
        $FF8900-$FF8913 : liste de (offset, valeur)."""
        result = []
        try:
            with open(self.trace_path, 'r', errors='replace') as f:
                for line in f:
                    m = MMIO_RE.match(line.strip())
                    if m:
                        result.append((int(m.group(1)), int(m.group(2))))
        except FileNotFoundError:
            pass
        return result

    def mmio_mark(self):
        return len(self.mmio_writes())

    def mmio_since(self, mark):
        return self.mmio_writes()[mark:]

    def ym_state(self):
        """État courant des registres YM (dernière écriture par registre).

        Retourne un dict : perA/volA, perB/volB, perC/volC, mixer, noise,
        plus 'regs' (dict registre -> valeur) et 'writes' (historique YM).
        """
        regs = {}
        writes = []
        for sel, val in self.trace_writes():
            if sel < 16:
                regs[sel] = val
                writes.append((sel, val))
        def period(lo, hi):
            return regs.get(lo, 0) | ((regs.get(hi, 0) & 0x0F) << 8)
        return {
            'perA': period(0, 1), 'volA': regs.get(8, 0) & 0x1F,
            'perB': period(2, 3), 'volB': regs.get(9, 0) & 0x1F,
            'perC': period(4, 5), 'volC': regs.get(10, 0) & 0x1F,
            'mixer': regs.get(7, 0), 'noise': regs.get(6, 0),
            'regs': regs, 'writes': writes,
        }

    # -- cycle de vie ----------------------------------------------------
    def close(self):
        self._drain_stop = True
        try:
            if self._fd is not None:
                os.close(self._fd)
        except OSError:
            pass
        try:
            self.proc.kill()
        except Exception:
            pass
        try:
            os.close(self._master)
        except OSError:
            pass
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
