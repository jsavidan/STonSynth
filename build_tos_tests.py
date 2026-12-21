#!/usr/bin/env python3
"""Minimal step-by-step .TOS test binaries for STonSynth loadprg.

Step 1: hello.tos    - GEMDOS Cconws (trap #1) welcome message, then idle loop.
Step 2: initonly.tos - ACIA master reset + 8N1 config, YM mixer init, then idle.
Step 3: wraptest.tos - spec rev 0.2 section 3.1 : sélecteur 16 -> registre YM 0
                       en lecture ET écriture, identique present on/off.
Step 4: (full program is built by build_midisyn.py)

All code is PC-relative (lea label(pc),a0) so the binary is independent of
the load base. Strings are padded to even addresses (68000 word alignment).
"""
import struct
from pathlib import Path

class M68K:
    def __init__(self):
        self.b = bytearray()
        self.labels = {}
        self.fixups = []
    def pos(self): return len(self.b)
    def w(self, n): self.b.extend(struct.pack('>H', n & 0xffff))
    def l(self, n): self.b.extend(struct.pack('>I', n & 0xffffffff))
    def label(self, name):
        assert name not in self.labels, name
        self.labels[name] = self.pos()
    def rel(self, opcode, label):
        self.w(opcode); self.fixups.append((self.pos(), label)); self.w(0)
    def branch(self, opcode, label): self.rel(opcode, label)
    def finish(self):
        for at, name in self.fixups:
            if name not in self.labels: raise ValueError('Unknown label: ' + name)
            delta = self.labels[name] - at
            if not -32768 <= delta <= 32767: raise ValueError('Branch too far: ' + name)
            struct.pack_into('>h', self.b, at, delta)
        return bytes(self.b)

def gemdos_cconws(s, msg_label):
    """lea msg(pc),a0 ; move.l a0,-(sp) ; move.w #9,-(sp) ; trap #1 ; addq.l #6,sp"""
    s.rel(0x41fa, msg_label)       # lea msg(pc),a0
    s.w(0x2f08)                    # move.l a0,-(sp)
    s.w(0x3f3c); s.w(9)            # move.w #9,-(sp)   (Cconws)
    s.w(0x4e41)                    # trap #1           (GEMDOS)
    s.w(0x5c8f)                    # addq.l #6,sp

def gemdos_cconout(s, ch):
    """move.w #ch,-(sp) ; move.w #5,-(sp) ; trap #1 ; addq.l #6,sp"""
    s.w(0x3f3c); s.w(ch)           # move.w #ch,-(sp)
    s.w(0x3f3c); s.w(5)            # move.w #5,-(sp)   (Cconout)
    s.w(0x4e41)                    # trap #1
    s.w(0x5c8f)                    # addq.l #6,sp

def idle_loop(s):
    s.label('idle')
    s.branch(0x6000, 'idle')       # bra.s idle (word disp, assembler picks)

def emit(name, text):
    # ABSFLAG=0 + empty relocation table (long 0): most portable form.
    # STonSynth loadprg reads only text+data, so the trailing 4 bytes are
    # harmless there; real TOS/Hatari see "no fixups" and load as-is.
    header = struct.pack('>HIIIIIIH', 0x601a, len(text), 0, 0, 0, 0, 0, 0)
    reloc = struct.pack('>I', 0)
    out = Path(__file__).resolve().parent / name
    out.write_bytes(header + text + reloc)
    print(f'Generated {name}: {len(header)+len(text)+len(reloc)} bytes, TEXT={len(text)}')

# ---------------------------------------------------------------- hello.tos
s = M68K()
s.label('start')
gemdos_cconws(s, 'msg')
gemdos_cconout(s, ord('!'))
idle_loop(s)
s.label('msg')
msg = b'Hello from bare 68K (GEMDOS Cconws)!\r\n\x00'
s.b.extend(msg)
if len(s.b) % 2: s.b.append(0)     # word alignment
emit('hello.tos', s.finish())

# ------------------------------------------------------------- initonly.tos
s = M68K()
s.label('start')
# ACIA MIDI: master reset, then 8N1 /16, RX IRQ disabled
s.w(0x13fc); s.w(0x03); s.l(0xfffffc04)   # move.b #3,$fffffc04
s.w(0x13fc); s.w(0x15); s.l(0xfffffc04)   # move.b #$15,$fffffc04
# YM: mute channel A volume, enable channel A tone in mixer
s.w(0x13fc); s.w(8); s.l(0xffff8800)      # select reg 8
s.w(0x13fc); s.w(0); s.l(0xffff8802)      # volume 0
s.w(0x13fc); s.w(7); s.l(0xffff8800)      # select reg 7
s.w(0x1239); s.l(0xffff8800)              # move.b $ffff8800,d1 (read mixer)
s.w(0x0201); s.w(0x00c0)                  # andi.b #$c0,d1
s.w(0x0001); s.w(0x003e)                  # ori.b #$3e,d1
s.w(0x13fc); s.w(7); s.l(0xffff8800)      # select reg 7
s.w(0x13c1); s.l(0xffff8802)              # move.b d1,$ffff8802
gemdos_cconws(s, 'msg')
idle_loop(s)
s.label('msg')
msg = b'ACIA+YM init done, idle.\r\n\x00'
s.b.extend(msg)
if len(s.b) % 2: s.b.append(0)
emit('initonly.tos', s.finish())

# ------------------------------------------------------------ wraptest.tos
# Spec rev 0.2 section 3.1 (decision 1, figee) : le selecteur ecrit sur
# $FF8800 est decode sur 4 bits TOUJOURS — le selecteur 16 alias donc le
# registre YM 0 en LECTURE et en ECRITURE, que l'AT2150A soit present ou
# non, et AUCUN registre AT2150 n'est accessible via $FF8800/$FF8802.
# Ce mini-TOS verifie les deux sens du wrap + un registre temoin (YM 1
# inchange) ; il n'effectue aucune ecriture dans la fenetre MMIO $FF8900
# (verifie cote emulateur par l'absence de lignes 'M' dans la trace
# STONSYNTH_YM_TRACE).
# Canal de resultat : la console GEMDOS n'atteint pas le PTY en mode
# headless (-n) ; le programme ecrit donc un code resultat dans le
# registre YM 14 (port A, sans effet audio) — 0x50 ('P') = PASS, 0xF1/
# 0xF2/0xF3 = echec du controle 1/2/3 — visible dans la trace YM.
# Test automatise : tools/test_wraptest.py (present on/off, traces
# identiques).
def put_msg(s, label, text):
    if len(s.b) % 2: s.b.append(0)     # word alignment
    s.label(label)
    s.b.extend(text + b'\x00')
    if len(s.b) % 2: s.b.append(0)

def ym_result(s, code):
    """move.b #14,$ffff8800 ; move.b #code,$ffff8802 — signal de resultat
    dans la trace STONSYNTH_YM_TRACE (ligne 'W 14 <code>')."""
    s.w(0x13fc); s.w(14);     s.l(0xffff8800)
    s.w(0x13fc); s.w(code);   s.l(0xffff8802)

s = M68K()
s.label('start')
# temoin : valeur courante du registre YM 1 (ne doit pas bouger)
s.w(0x13fc); s.w(1);    s.l(0xffff8800)   # move.b #1,$ffff8800
s.w(0x1e39); s.l(0xffff8800)              # move.b $ffff8800,d7
# sens 1 : ecriture via selecteur 0, relecture via selecteur 16
s.w(0x13fc); s.w(0);    s.l(0xffff8800)   # move.b #0,$ffff8800
s.w(0x13fc); s.w(0x5a); s.l(0xffff8802)   # move.b #$5a,$ffff8802 -> reg 0
s.w(0x13fc); s.w(16);   s.l(0xffff8800)   # move.b #16,$ffff8800 (wrap -> reg 0)
s.w(0x1039); s.l(0xffff8800)              # move.b $ffff8800,d0
s.w(0x0c00); s.w(0x5a)                    # cmpi.b #$5a,d0
s.branch(0x6600, 'fail1')                 # bne.w fail1
# sens 2 : ecriture via selecteur 16, relecture via selecteur 0
s.w(0x13fc); s.w(16);   s.l(0xffff8800)   # move.b #16,$ffff8800
s.w(0x13fc); s.w(0xa5); s.l(0xffff8802)   # move.b #$a5,$ffff8802 -> reg 0 (wrap)
s.w(0x13fc); s.w(0);    s.l(0xffff8800)   # move.b #0,$ffff8800
s.w(0x1039); s.l(0xffff8800)              # move.b $ffff8800,d0
s.w(0x0c00); s.w(0xa5)                    # cmpi.b #$a5,d0
s.branch(0x6600, 'fail2')                 # bne.w fail2
# temoin : le registre YM 1 n'a pas ete touche par les acces wrap
s.w(0x13fc); s.w(1);    s.l(0xffff8800)   # move.b #1,$ffff8800
s.w(0x1039); s.l(0xffff8800)              # move.b $ffff8800,d0
s.w(0xb007)                               # cmp.b d7,d0
s.branch(0x6600, 'fail3')                 # bne.w fail3
ym_result(s, 0x50)                        # 'P' = PASS
gemdos_cconws(s, 'msg_pass')
s.branch(0x6000, 'idle')                  # bra.w idle
s.label('fail1')
ym_result(s, 0xf1)
gemdos_cconws(s, 'msg_fail1')
s.branch(0x6000, 'idle')
s.label('fail2')
ym_result(s, 0xf2)
gemdos_cconws(s, 'msg_fail2')
s.branch(0x6000, 'idle')
s.label('fail3')
ym_result(s, 0xf3)
gemdos_cconws(s, 'msg_fail3')
s.label('idle')
s.branch(0x6000, 'idle')                  # bra.w idle
put_msg(s, 'msg_pass', b'WRAPTEST PASS: selecteur 16 -> registre YM 0 en lecture+ecriture, reg 1 intact\r\n')
put_msg(s, 'msg_fail1', b'WRAPTEST FAIL: lecture via selecteur 16 != registre YM 0\r\n')
put_msg(s, 'msg_fail2', b'WRAPTEST FAIL: ecriture via selecteur 16 != registre YM 0\r\n')
put_msg(s, 'msg_fail3', b'WRAPTEST FAIL: registre YM 1 modifie par les acces wrap\r\n')
emit('wraptest.tos', s.finish())