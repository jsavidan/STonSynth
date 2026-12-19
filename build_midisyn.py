#!/usr/bin/env python3
"""Autonomous MIDISYN.TOS generator: Python stdlib only, Motorola 68000.
Atari TOS GEMDOS console + bare MIDI ACIA polling, YM2149 channel A,
notes 48..84, with YM2149 vs AT2150A detection.
No external assembler, no relocation table, no ROM embedding.

History:
- v2 had a GEMDOS Super(0) call with a broken stack cleanup.
- v3 removed Super(0) entirely (PSG/ACIA are not protected on 68000/TOS,
  pure polling works in user mode), fixed the inverted first/second MIDI
  data byte condition, and cleared the high bits of D0 before the period
  table index.
- v4 re-introduces OS calls, but ONLY GEMDOS console services that STonSynth
  now provides natively even with no TOS/cartridge installed (direct trap #1
  dispatch when the GEMDOS vector is null):
    * welcome message via Cconws (function 9),
    * YM2149 vs AT2150A detection, reported via Cconws,
    * console echo via Cconout (function 5): 'N' on Note On, '-' on Note Off.
- v5 adds MIDI Control Change (0xB0) support for the AT2150A resonant
  filter (ignored on a plain YM2149 to protect its registers):
    * CC 74 (Brightness)    -> CUTOFF    0-127 -> 0-254 (x2)
    * CC 71 (Resonance)     -> RESONANCE 0-127 -> 0-15  (>>3)
    * CC 75 (Sound Ctrl #6) -> MODE      <43=LP, 43-84=BP, >=85=HP
    * CC 76 (Sound Ctrl #7) -> EN        <64=bypass, >=64=enable
  All channels are accepted (status & $F0 is compared).
  All strings are reached with lea label(pc),a0 (PC-relative, independent
  of the load base) and padded to even addresses (68000 word alignment).

Chip detection principle: the YM2149 decodes only 4 register address bits,
so selecting register 16 wraps to register 0. The AT2150A exposes its
extension registers at select values 16..23 on the same $FF8800/$FF8802
ports. We write a sentinel ($A5) in YM register 0, select 16 and read back:
  - YM2149  -> reads register 0 -> $A5 (the sentinel)
  - AT2150A -> reads its ID register -> $50 (AT2150_ID_VALUE)
The same binary therefore works on both chips.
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
    def movq(self, n, d): self.w(0x7000 | (d << 9) | (n & 255))
    def movb(self, src, dst): self.w(0x1000 | (dst << 9) | src)
    def testb(self, d): self.w(0x4a00 | d)
    def clrb(self, d): self.w(0x4200 | d)
    def cmpb(self, n, d): self.w(0x0c00 | d); self.w(n)
    def andb(self, n, d): self.w(0x0200 | d); self.w(n)
    def orib(self, n, d): self.w(0x0000 | d); self.w(n)
    def ym_select(self, reg):
        self.w(0x13fc); self.w(reg); self.l(0xffff8800) # MOVE.B #reg,$FFFF8800
    def ym_data(self, d=1):
        self.w(0x13c0 | d); self.l(0xffff8802) # MOVE.B Dn,$FFFF8802
    def ym_data_imm(self, v):
        self.w(0x13fc); self.w(v); self.l(0xffff8802) # MOVE.B #v,$FFFF8802
    def ym_write(self, reg, d=1): self.ym_select(reg); self.ym_data(d)
    def cconws(self, msg_label):
        """GEMDOS Cconws (9): lea msg(pc),a0; move.l a0,-(sp);
        move.w #9,-(sp); trap #1; addq.l #6,sp"""
        self.rel(0x41fa, msg_label)   # lea msg(pc),a0
        self.w(0x2f08)                # move.l a0,-(sp)
        self.w(0x3f3c); self.w(9)     # move.w #9,-(sp)
        self.w(0x4e41)                # trap #1 (GEMDOS)
        self.w(0x5c8f)                # addq.l #6,sp
    def cconout(self, ch):
        """GEMDOS Cconout (5): move.w #ch,-(sp); move.w #5,-(sp);
        trap #1; addq.l #6,sp"""
        self.w(0x3f3c); self.w(ch)    # move.w #ch,-(sp)
        self.w(0x3f3c); self.w(5)     # move.w #5,-(sp)
        self.w(0x4e41)                # trap #1 (GEMDOS)
        self.w(0x5c8f)                # addq.l #6,sp
    def string(self, label, text):
        """Emit an even-aligned NUL-terminated string."""
        if self.pos() % 2: self.b.append(0)
        self.label(label)
        self.b.extend(text + b'\x00')
    def finish(self):
        for at, name in self.fixups:
            if name not in self.labels: raise ValueError('Unknown label: ' + name)
            delta = self.labels[name] - at
            if not -32768 <= delta <= 32767: raise ValueError('Branch too far: ' + name)
            struct.pack_into('>h', self.b, at, delta)
        return bytes(self.b)

s = M68K()

# Bare MIDI ACIA polling; BIOS MIDI trap #13 is intentionally avoided.
# d3=chip flag (0=YM2149, 1=AT2150A), d4=running status, d5=first-data
# pending, d6=first data, d7=active MIDI note ($ff = none).
s.label('start')

# --- Welcome message (GEMDOS Cconws, callable in user mode) ---
s.cconws('msg_welcome')

# --- Chip detection: YM2149 vs AT2150A ---
# Sentinel in YM register 0 (channel A period low).
s.ym_select(0)
s.ym_data_imm(0xa5)
# Select "register 16": wraps to reg 0 on a YM2149, selects the AT2150A
# ID register on an AT2150A.
s.ym_select(16)
s.w(0x1039); s.l(0xffff8800)       # move.b $ffff8800,d0 (read back)
s.cmpb(0x50, 0)                    # AT2150_ID_VALUE
s.branch(0x6700, 'is_at2150')      # BEQ
s.movq(0, 3)                       # chip flag: YM2149
s.cconws('msg_ym')
s.branch(0x6000, 'detect_done')
s.label('is_at2150')
s.movq(1, 3)                       # chip flag: AT2150A
# If CUTOFF reads 0 (bare-hardware power-on default = 40 Hz, inaudible LP),
# raise it to the audible default; keep any user-set value otherwise.
# Matches AT2150_DEFAULT_CUTOFF in at2150.h. EN (CTRL) is left untouched:
# bypass until CC76 or shell "at2150 on".
AT2150_DEFAULT_CUTOFF = 160       # ≈ 1,4 kHz ; 0 = 40 Hz → LP inaudible
s.ym_select(19)                                    # AT2150 CUTOFF
s.w(0x1239); s.l(0xffff8800)                       # move.b $ffff8800,d1 (read)
s.testb(1)                                         # tst.b d1
s.branch(0x6600,'cutoff_ok')                       # bne: keep user value
s.ym_select(19)
s.ym_data_imm(AT2150_DEFAULT_CUTOFF)               # write default (select persists)
s.label('cutoff_ok')
s.cconws('msg_at2150')
s.label('detect_done')
# Restore YM register 0.
s.ym_select(0)
s.ym_data_imm(0)

# Configure MIDI 6850: master reset, then 8N1 at /16, RX IRQ disabled.
s.w(0x13fc); s.w(0x03); s.l(0xfffffc04)
s.w(0x13fc); s.w(0x15); s.l(0xfffffc04)
s.movq(0,1)
for idx in (8,9,10): s.ym_write(idx)   # mute all channel volumes
s.ym_select(7)
s.w(0x1239); s.l(0xffff8800)       # read YM mixer register
s.andb(0xc0,1); s.orib(0x3e,1)     # enable tone A/B/C, keep noise bits
s.ym_write(7)

s.label('loop')
s.w(0x1039); s.l(0xfffffc04)       # move.b $fffffc04,d0
s.w(0x0800); s.w(0)               # btst #0,d0 (RX ready)
s.branch(0x6700,'loop')           # BEQ
s.w(0x1039); s.l(0xfffffc06)       # move.b $fffffc06,d0
# MIDI real-time: ignore >= $F8, preserve running status.
s.cmpb(0xf8,0); s.branch(0x6400,'loop')   # BCC
s.w(0x0800); s.w(7)               # btst #7,d0 (status vs data)
s.branch(0x6700,'data_byte')      # BEQ
s.cmpb(0xf0,0); s.branch(0x6400,'system_status') # BCC
s.movb(0,4); s.clrb(5); s.branch(0x6000,'loop')  # channel status -> running status
s.label('system_status')
s.clrb(4); s.clrb(5); s.branch(0x6000,'loop')
s.label('data_byte')
s.testb(4); s.branch(0x6700,'loop')       # no running status -> ignore
s.movb(4,2); s.andb(0xf0,2)               # d2 = status & $f0
s.cmpb(0xc0,2); s.branch(0x6700,'one_byte')  # program change
s.cmpb(0xd0,2); s.branch(0x6700,'one_byte')  # channel pressure
# FIX 2 (v3): 0x6600 = BNE. The first data byte (d5==0) must be stored,
# the second one dispatched; the old code had it inverted.
s.testb(5); s.branch(0x6600,'second_data')   # BNE
s.movb(0,6); s.movq(1,5); s.branch(0x6000,'loop')
s.label('one_byte')
s.clrb(5); s.branch(0x6000,'loop')
s.label('second_data')
s.clrb(5)
s.cmpb(0x90,2); s.branch(0x6700,'note_on')
s.cmpb(0x80,2); s.branch(0x6700,'note_off')
s.cmpb(0xB0,2); s.branch(0x6700,'cc')       # Control Change
s.branch(0x6000,'loop')
s.label('note_on')
s.testb(0); s.branch(0x6700,'note_off') # velocity zero -> note off
s.movb(6,0)
# FIX 3 (v3): MOVE.B only modifies the low byte; clear the high bits of
# D0 before using it as an index into the period table.
s.w(0x0240); s.w(0x00ff)            # andi.w #$ff,d0
s.cmpb(48,0); s.branch(0x6500,'loop') # BCS/BLO
s.cmpb(84,0); s.branch(0x6200,'loop') # BHI
s.movb(0,7)                         # active_note (d7.b)
s.w(0x0440); s.w(48)                # subi.w #48,d0
s.w(0xd040)                         # add.w d0,d0
s.rel(0x41fa,'period_table')        # lea period_table(pc),a0
s.w(0x3230); s.w(0x0000)           # move.w (a0,d0.w),d1
s.ym_write(0)                       # YM period low
s.w(0xe049)                         # lsr.w #8,d1
s.ym_write(1)                       # YM period high
s.movq(15,1); s.ym_write(8)        # channel A volume
s.cconout(ord('N'))                 # console echo: note on
s.branch(0x6000,'loop')
s.label('note_off')
s.w(0xbC07)                         # cmp.b d7,d6 (D6 - D7)
s.branch(0x6600,'loop')             # BNE: not the active note
s.movq(-1,7); s.movq(0,1); s.ym_write(8)
s.cconout(ord('-'))                 # console echo: note off
s.branch(0x6000,'loop')

# --- Control Change (0xB0): AT2150A resonant filter ---
# d6 = CC number, d0 = value (0-127), d3 = chip flag (1 = AT2150A detected).
# Mapping (standard MIDI CCs where they exist, logical free ones otherwise):
#   CC 74 (Brightness)    -> CUTOFF    0-127 -> 0-254 (x2)
#   CC 71 (Resonance)     -> RESONANCE 0-127 -> 0-15  (>>3)
#   CC 75 (Sound Ctrl #6) -> MODE      <43=LP, 43-84=BP, >=85=HP
#   CC 76 (Sound Ctrl #7) -> EN        <64=bypass, >=64=enable
# CCs are IGNORED unless an AT2150A was detected (d3=1): on a plain YM2149
# the selects >= 16 wrap to YM registers 0-7 and would corrupt the sound.
# AT2150 registers are reached with select 16+k on $FF8800 (k = reg index):
#   18 = CTRL (EN bit0, MODE bits1-2), 19 = CUTOFF, 20 = RESONANCE.
s.label('cc')
s.testb(3); s.branch(0x6700,'loop')         # tst.b d3 / beq: no AT2150 -> ignore
s.cmpb(74,6); s.branch(0x6700,'cc_cutoff')
s.cmpb(71,6); s.branch(0x6700,'cc_res')
s.cmpb(75,6); s.branch(0x6700,'cc_mode')
s.cmpb(76,6); s.branch(0x6700,'cc_en')
s.branch(0x6000,'loop')
s.label('cc_cutoff')
s.w(0xd000)                                 # add.b d0,d0 (x2: 0-127 -> 0-254)
s.ym_select(19)                             # AT2150 CUTOFF
s.ym_data(0)                                # move.b d0,$ffff8802
s.branch(0x6000,'loop')
s.label('cc_res')
s.w(0xe608)                                 # lsr.b #3,d0 (0-127 -> 0-15)
s.ym_select(20)                             # AT2150 RESONANCE
s.ym_data(0)
s.branch(0x6000,'loop')
s.label('cc_mode')
s.cmpb(43,0); s.branch(0x6500,'cc_mode_lp') # value < 43 -> LP
s.cmpb(85,0); s.branch(0x6500,'cc_mode_bp') # value < 85 -> BP
s.movq(4,2)                                 # HP: mode 2 << 1 = 4
s.branch(0x6000,'cc_mode_write')
s.label('cc_mode_bp')
s.movq(2,2)                                 # BP: mode 1 << 1 = 2
s.branch(0x6000,'cc_mode_write')
s.label('cc_mode_lp')
s.movq(0,2)                                 # LP: mode 0
s.label('cc_mode_write')
s.ym_select(18)                             # AT2150 CTRL
s.w(0x1239); s.l(0xffff8800)                # move.b $ffff8800,d1 (read CTRL)
s.w(0x0201); s.w(0x00f9)                    # andi.b #$f9,d1 (clear MODE bits)
s.w(0x8202)                                 # or.b d2,d1 (set new MODE)
s.ym_select(18)
s.ym_data(1)                                # move.b d1,$ffff8802
s.branch(0x6000,'loop')
s.label('cc_en')
s.ym_select(18)                             # AT2150 CTRL
s.w(0x1239); s.l(0xffff8800)                # move.b $ffff8800,d1 (read CTRL)
s.cmpb(64,0); s.branch(0x6500,'cc_en_off')  # value < 64 -> bypass
s.w(0x0001); s.w(0x0001)                    # ori.b #$01,d1 (EN=1)
s.branch(0x6000,'cc_en_write')
s.label('cc_en_off')
s.w(0x0201); s.w(0x00fe)                    # andi.b #$fe,d1 (EN=0)
s.label('cc_en_write')
s.ym_select(18)
s.ym_data(1)                                # move.b d1,$ffff8802
s.branch(0x6000,'loop')
# No GEMDOS shutdown while bare polling. Reset emulator to stop.
s.label('period_table')
for note in range(48,85):
    period = round(2_000_000 / (16 * 440 * 2 ** ((note-69)/12)))
    s.w(period)

# Strings (even-aligned, PC-relative).
s.string('msg_welcome', b'MiST Sound Station MIDISYN - MIDI to PSG\r\n')
s.string('msg_ym', b'YM2149 detected\r\n')
s.string('msg_at2150', b'AT2150A detected (resonant filter)\r\nCC74=cutoff CC71=reso CC75=mode CC76=on/off\r\n')

text = s.finish()
# Atari GEMDOS executable header: 0x601A + text/data/bss/symbols/reserved/flags.
# ABSFLAG=0 + EMPTY relocation table (a single long 0 = "no fixups"): this is
# the most portable form — some TOS versions handle ABSFLAG=1 incorrectly.
# The code is fully PC-relative (branches, lea label(pc)) plus absolute
# hardware addresses ($FF8xxx/$FFFCxx), so an empty reloc table is correct:
# the binary runs at any load address on a stock ST, Hatari, EmuTOS or MiST.
# STonSynth's loadprg ignores the flag and reads only text+data, so the
# trailing 4 bytes are harmless there too.
header = struct.pack('>HIIIIIIH', 0x601a, len(text), 0, 0, 0, 0, 0, 0)
reloc = struct.pack('>I', 0)          # empty relocation table
assert len(header)==28
out = Path(__file__).resolve().parent / 'MIDISYN.TOS'
out.write_bytes(header+text+reloc)
print(f'Generated {out.name}: {len(header+text+reloc)} bytes, TEXT={len(text)} bytes, no external assembler')
print('Header: ABSFLAG=0 + empty relocation table (max portability)')
print('Label offsets:', ', '.join(f'{k}=${v:04X}' for k,v in s.labels.items()))