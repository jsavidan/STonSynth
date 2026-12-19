#!/usr/bin/env python3
"""Minimal step-by-step .TOS test binaries for STonSynth loadprg.

Step 1: hello.tos    - GEMDOS Cconws (trap #1) welcome message, then idle loop.
Step 2: initonly.tos - ACIA master reset + 8N1 config, YM mixer init, then idle.
Step 3: (full program is built by build_midisyn.py)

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