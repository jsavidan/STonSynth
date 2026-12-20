#!/usr/bin/env python3
"""Autonomous MIDISYN.TOS generator: Python stdlib only, Motorola 68000.
Atari TOS GEMDOS console + bare MIDI ACIA polling, YM2149 3 voices,
notes 48..84, with YM2149 vs AT2150A detection, unison + pitch detune.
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
    * CC 7  (Channel Volume) -> VOLUME    0-127 (direct, gain=v/64, 64=unity)
    * CC 74 (Brightness)    -> CUTOFF    0-127 (direct, 7-bit register)
    * CC 71 (Resonance)     -> RESONANCE 0-127 -> 0-15  (>>3)
    * CC 75 (Sound Ctrl #6) -> MODE      <43=LP, 43-84=BP, >=85=HP
    * CC 76 (Sound Ctrl #7) -> EN        <64=bypass, >=64=enable
  All channels are accepted (status & $F0 is compared).
- v6 adds UNISON + PITCH DETUNE, pure software on the historical YM2149
  registers only (no AT2150A extension register is touched):
    * CC 102 (unison on/off) : <64 = off, >=64 = on. Off (default) keeps
      the v5 monophonic behaviour exactly (every Note On takes channel A).
      On: each Note On allocates the note on TWO voices (main + duplicate).
    * CC 103 (detune) : 0..127 mapped linearly to 0..50 cents. The duplicate
      voice gets period = period x 2^(cents/1200) via a precomputed Q15
      factor LUT (integer mulu.w only, no float, no division at Note On).
      Applies to NEW notes only (documented choice).
    * Voice allocator: note table (4 slots) + voice table (3 voices).
      Stealing takes the OLDEST note's voice, its duplicate first then its
      main; a note that loses its main is promoted on its duplicate and
      only dies when it loses its last voice (never an orphan voice).
      Note Off releases both voices of the note atomically.
    * Switching unison on/off while notes are held changes nothing for the
      held notes; only subsequent Note Ons follow the new mode.
  See MIDISYN-UNISON-NOTES.md for the full design decisions.
- v7 (chantier de conformite AT2150A spec rev 0.2, 20/12/2026) : l'acces au
  filtre passe par la fenetre MMIO independante $FF8900 (MOVE.B directs,
  offsets pairs) au lieu de l'alias des selecteurs YM 16-23 (supprime cote
  emulateur, decision 1) ; detection au boot par le cookie materiel AT25
  ($FF8910..$FF8913, 4 lectures, aucune ecriture) au lieu du sentinel par
  wrapping ; CC75/CC76 en read-modify-write sur CTRL ($FF8904) preservant
  l'autre champ. Mapping MIDI inchange (CC 7/71/74/75/76).
- v8 (arbitrage proprietaire du 20/12/2026, suite au probe Hatari) : la sonde
  cookie est PROTEGEE par un gestionnaire de bus error temporaire (vecteur
  $08 sauvegarde/restaure) — sur un ST stock/Hatari sans AT2150, la lecture
  de $FF8910 provoque un bus error ; le handler abandonne le frame
  d'exception (restauration de la pile sauvegardee) et saute au chemin
  YM2149. Le meme binaire fonctionne des lors sur STonSynth, MiST (modde ou
  non) et ST stock. Detection toujours sans aucune ecriture MMIO.

Chip detection principle (v7, spec AT2150A rev 0.2 section 4.9, fige) : the
AT2150A exposes a hardware COOKIE register in its independent MMIO window
$FF8900 (4 bytes at $FF8910..$FF8913, read-only, ASCII "AT25"). We read the
4 bytes and compare: present -> AT2150A path, absent (window reads 0, spec
4.1, never a bus error) -> pure YM2149 path with NO MMIO write at all.
No write is ever needed for detection, and the historical YM ports
$FF8800/$FF8802 are never used to reach extension registers (spec 3.1:
selectors always wrap to 4 bits like a plain YM2149).

All strings are reached with lea label(pc),a0 (PC-relative, independent
of the load base) and padded to even addresses (68000 word alignment).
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
    def bsr(self, label): self.rel(0x6100, label)   # bsr.w label
    def rts(self): self.w(0x4e75)
    def movq(self, n, d): self.w(0x7000 | (d << 9) | (n & 255))
    def movb(self, src, dst): self.w(0x1000 | (dst << 9) | src)      # move.b Ds,Dd
    def movw(self, src, dst): self.w(0x3000 | (dst << 9) | src)     # move.w Ds,Dd
    def testb(self, d): self.w(0x4a00 | d)
    def testw(self, d): self.w(0x4a40 | d)
    def clrb(self, d): self.w(0x4200 | d)
    def cmpb(self, n, d): self.w(0x0c00 | d); self.w(n)              # cmpi.b #n,Dd
    def cmpw(self, n, d): self.w(0x0c40 | d); self.w(n)             # cmpi.w #n,Dd
    def andb(self, n, d): self.w(0x0200 | d); self.w(n)             # andi.b #n,Dd
    def andw(self, n, d): self.w(0x0240 | d); self.w(n)             # andi.w #n,Dd
    def orib(self, n, d): self.w(0x0000 | d); self.w(n)             # ori.b #n,Dd
    def subi_w(self, n, d): self.w(0x0440 | d); self.w(n)           # subi.w #n,Dd
    def addi_b(self, n, d): self.w(0x0600 | d); self.w(n)           # addi.b #n,Dd
    def addq_b(self, n, d): self.w(0x5000 | ((n & 7) << 9) | d)
    def addq_w(self, n, d): self.w(0x5040 | ((n & 7) << 9) | d)
    def add_b(self, s, d): self.w(0xd000 | (d << 9) | s)            # add.b Ds,Dd
    def add_w(self, s, d): self.w(0xd040 | (d << 9) | s)            # add.w Ds,Dd
    def lsr_w(self, n, d): self.w(0xe048 | ((n & 7) << 9) | d)      # lsr.w #n,Dd
    def mulu(self, s, d): self.w(0xc0c0 | (d << 9) | s)             # mulu.w Ds,Dd
    def move_b_imm(self, n, d): self.w(0x103c | (d << 9)); self.w(n)   # move.b #n,Dd
    def move_w_imm(self, n, d): self.w(0x303c | (d << 9)); self.w(n)   # move.w #n,Dd
    # --- PC-relative data access (variables live in the loaded image) ---
    def lea(self, label, areg=0): self.rel(0x41fa | (areg << 9), label)  # lea label(pc),An
    def move_b_pcrel(self, label, dreg): self.rel(0x103a | (dreg << 9), label)
    def move_w_pcrel(self, label, dreg): self.rel(0x303a | (dreg << 9), label)
    def move_l_pcrel(self, label, dreg): self.rel(0x203a | (dreg << 9), label)  # move.l label(pc),Dn
    def store_l_pcrel(self, dreg, label):
        self.lea(label, 0); self.w(0x2080 | dreg)                                 # move.l Dn,(a0)
    def store_b_pcrel(self, dreg, label):
        self.lea(label, 0); self.w(0x1080 | dreg)                   # move.b Dn,(a0)
    def store_w_pcrel(self, dreg, label):
        self.lea(label, 0); self.w(0x3080 | dreg)                   # move.w Dn,(a0)
    def store_b_imm_pcrel(self, imm, label):
        self.lea(label, 0); self.w(0x10bc); self.w(imm)             # move.b #imm,(a0)
    # --- indexed addressing (d8=0,An,Xn.w) ---
    def move_b_ind(self, areg, xreg, dreg):                        # move.b (An,Xn.w),Dn
        self.w(0x1000 | (dreg << 9) | (6 << 3) | areg); self.w(xreg << 12)
    def move_b_ind_st(self, dreg, areg, xreg):                      # move.b Dn,(An,Xn.w)
        self.w(0x1000 | (areg << 9) | (6 << 6) | dreg); self.w(xreg << 12)
    def move_b_imm_ind(self, imm, areg, xreg):                      # move.b #imm,(An,Xn.w)
        self.w(0x1000 | (areg << 9) | (6 << 6) | (7 << 3) | 4)
        self.w(imm); self.w(xreg << 12)
    def move_w_ind(self, areg, xreg, dreg):                        # move.w (An,Xn.w),Dn
        self.w(0x3000 | (dreg << 9) | (6 << 3) | areg); self.w(xreg << 12)
    def move_w_ind_st(self, dreg, areg, xreg):                      # move.w Dn,(An,Xn.w)
        self.w(0x3000 | (areg << 9) | (6 << 6) | dreg); self.w(xreg << 12)
    def cmp_b_ind(self, areg, xreg, dreg):                          # cmp.b (An,Xn.w),Dn
        self.w(0xb000 | (dreg << 9) | (6 << 3) | areg); self.w(xreg << 12)
    def cmpi_b_ind(self, imm, areg, xreg):                          # cmpi.b #imm,(An,Xn.w)
        self.w(0x0c00 | (6 << 3) | areg); self.w(imm); self.w(xreg << 12)
    def tst_b_ind(self, areg, xreg):                                # tst.b (An,Xn.w)
        self.w(0x4a00 | (6 << 3) | areg); self.w(xreg << 12)
    def move_b_abs(self, dreg, addr):                               # move.b Dn,(addr).l
        self.w(0x13c0 | dreg); self.l(addr)
    def move_b_imm_abs(self, imm, addr):                            # move.b #imm,(addr).l
        self.w(0x13fc); self.w(imm); self.l(addr)
    # --- YM2149 registers ---
    def ym_select(self, reg):
        self.w(0x13fc); self.w(reg); self.l(0x00ff8800) # MOVE.B #reg,$FF8800
    def ym_data(self, d=1):
        self.w(0x13c0 | d); self.l(0x00ff8802) # MOVE.B Dn,$FF8802
    def ym_data_imm(self, v):
        self.w(0x13fc); self.w(v); self.l(0x00ff8802) # MOVE.B #v,$FF8802
    def ym_write(self, reg, d=1): self.ym_select(reg); self.ym_data(d)
    # --- AT2150A independent MMIO window $FF8900 (spec rev 0.2, 4.1/4.2) ---
    # Registres aux offsets pairs, acces par MOVE.B directs (plus de
    # poignee de main selecteur/donnee). Cookie AT25 en +$10..+$13.
    def mmio_read(self, dreg, addr):                         # move.b (addr).l,Dn
        self.w(0x1039 | (dreg << 9)); self.l(addr)
    def mmio_write(self, dreg, addr):                        # move.b Dn,(addr).l
        self.w(0x13c0 | dreg); self.l(addr)
    def mmio_write_imm(self, imm, addr):                     # move.b #imm,(addr).l
        self.w(0x13fc); self.w(imm); self.l(addr)
    def cconws(self, msg_label):
        """GEMDOS Cconws (9): lea msg(pc),a0; move.l a0,-(sp);
        move.w #9,-(sp); trap #1; addq.l #6,sp"""
        self.rel(0x41fa, msg_label)   # lea msg(pc),a0
        self.w(0x2f08)                # move.l a0,-(sp)
        self.w(0x3f3c); self.w(9)     # move.w #9,-(sp)
        self.w(0x4e41)                # trap #1 (GEMDOS)
        self.w(0x5c8f)                # addq.l #6,sp
    def cconout(self, ch):
        """GEMDOS Cconout (fonction 2 ; la fonction 5 est Cprnout
        imprimante, qui bloque sans imprimante) : move.w #ch,-(sp);
        move.w #2,-(sp); trap #1; addq.l #6,sp"""
        self.w(0x3f3c); self.w(ch)    # move.w #ch,-(sp)
        self.w(0x3f3c); self.w(2)     # move.w #2,-(sp) Cconout
        self.w(0x4e41)                # trap #1
        self.w(0x5c8f)                # addq.l #6,sp
    def string(self, label, text):
        """Emit an even-aligned NUL-terminated string."""
        if self.pos() % 2: self.b.append(0)
        self.label(label)
        self.b.extend(text + b'\x00')
    def align(self):
        if self.pos() % 2: self.b.append(0)
    def db(self, label, values):
        self.label(label)
        self.b.extend(bytes(v & 0xff for v in values))
    def dw(self, label, values):
        self.align()
        self.label(label)
        for v in values: self.w(v)
    def finish(self):
        for at, name in self.fixups:
            if name not in self.labels: raise ValueError('Unknown label: ' + name)
            delta = self.labels[name] - at
            if not -32768 <= delta <= 32767: raise ValueError('Branch too far: ' + name)
            struct.pack_into('>h', self.b, at, delta)
        return bytes(self.b)

s = M68K()

# Bare MIDI ACIA polling; BIOS MIDI trap #13 is intentionally avoided.
# Register map (preserved across the whole program):
#   d4 = running status,
#   d5 = first-data pending, d6 = first data byte (note / CC number).
#   d0-d2, d7, a0-a4 = scratch. Note/voice state lives in memory
#   variables (PC-relative), see MIDISYN-UNISON-NOTES.md.
s.label('start')

# --- Passer en mode superviseur : sous un vrai GEMDOS (TOS reel, EmuTOS,
#     Hatari), les acces aux registres materiel ($FF8xxx) en mode
#     UTILISATEUR provoquent un bus error. Super(0) entre en mode
#     superviseur en conservant la pile ; MIDISYN ne rend jamais la main
#     (boucle de poll infinie), donc pas besoin de restaurer le mode.
#     (Corrige le commentaire v3 qui affirmait a tort que le PSG/ACIA
#     n'etaient pas proteges : ils le sont sous un vrai TOS.) ---
s.w(0x42a7)              # clr.l -(sp)          ; Super(0)
s.w(0x3f3c); s.w(0x20)   # move.w #$20,-(sp)   ; fonction GEMDOS Super
s.w(0x4e41)              # trap #1 (GEMDOS)
s.w(0x5c8f)              # addq.l #6,sp

# --- Welcome message (GEMDOS Cconws, callable in user mode) ---
s.cconws('msg_welcome')

# --- Chip detection: cookie matériel AT25 (spec rev 0.2 section 4.9, figé),
# --- sonde PROTEGEE par gestionnaire de bus error (arbitrage propriétaire
# --- du 20/12/2026) : sur un ST stock / Hatari sans AT2150, la lecture de
# --- $FF8910 provoque un bus error (adresse non décodée — constaté par probe
# --- Hatari). On installe un handler temporaire sur le vecteur $08 qui
# --- abandonne le frame d'exception (restauration de la pile sauvegardée)
# --- et saute au chemin YM2149. Le vecteur d'origine est restauré dans tous
# --- les chemins. La détection reste non destructive : aucune écriture dans
# --- la fenêtre MMIO, et le même binaire fonctionne sur STonSynth, MiST
# --- (moddé ou non) et ST stock.
# Fenêtre MMIO indépendante $FF8900 : 4 lectures octet en $FF8910..$FF8913,
# comparaison à l'ASCII "AT25" ($41 $54 $32 $35). Sans AT2150 : bus error
# (handler -> chemin YM2149) ou fenêtre qui lit 0 (spec 4.1) -> octet
# différent -> chemin YM2149. Dans les deux cas : aucune écriture MMIO.
AT2150_BASE   = 0x00FF8900
REG_ID        = AT2150_BASE + 0x00
REG_REV       = AT2150_BASE + 0x02
REG_CTRL      = AT2150_BASE + 0x04
REG_CUTOFF    = AT2150_BASE + 0x06
REG_RESONANCE = AT2150_BASE + 0x08
REG_STATUS    = AT2150_BASE + 0x0A
REG_VOLUME    = AT2150_BASE + 0x0C
REG_COOKIE    = AT2150_BASE + 0x10          # "AT25", 4 octets lecture seule

# Sauvegarde du vecteur bus error ($08) et de la pile, installation du handler.
s.w(0x2038); s.w(0x0008)                    # move.l $8.w,d0
s.store_l_pcrel(0, 'old_buserr')            # move.l d0,old_buserr(pc)
s.lea('saved_sp', 0); s.w(0x208f)           # move.l sp,(a0) -> saved_sp
s.lea('buserr_handler', 0)                  # lea buserr_handler(pc),a0
s.w(0x21c8); s.w(0x0008)                    # move.l a0,$8.w

for i, byte in enumerate(b'AT25'):
    s.mmio_read(0, REG_COOKIE + i)
    s.cmpb(byte, 0)
    s.branch(0x6600, 'detect_ym')           # BNE: octet different -> YM2149
# Cookie présent : restaurer le vecteur puis chemin AT2150.
s.move_l_pcrel('old_buserr', 0)             # move.l old_buserr(pc),d0
s.w(0x21c0); s.w(0x0008)                    # move.l d0,$8.w
# Cookie présent : lire ID/REV (version du silicium, informatif).
s.mmio_read(1, REG_ID)                      # d1 = ID ($50)
s.mmio_read(2, REG_REV)                     # d2 = REV ($01)
s.store_b_imm_pcrel(1,'chip_flag')          # chip flag: AT2150A (memoire)
s.cconws('msg_at2150')
# Si CUTOFF lit 0 (défaut brut inaudible = 40 Hz), monter au défaut audible ;
# conserver toute valeur utilisateur sinon. Écriture MOVE.B directe.
# Correspond à AT2150_DEFAULT_CUTOFF dans at2150.h (7-bit: 0..127).
# EN (CTRL) n'est pas touché : bypass jusqu'à CC76 ou shell "at2150 on".
AT2150_DEFAULT_CUTOFF = 80        # ≈ 1,4 kHz (fc=40·300^(c/127)) ; 0 = 40 Hz → LP inaudible
s.mmio_read(0, REG_CUTOFF)
s.testb(0)
s.branch(0x6600,'cutoff_ok')                # bne: garder la valeur utilisateur
s.mmio_write_imm(AT2150_DEFAULT_CUTOFF, REG_CUTOFF)
s.label('cutoff_ok')
s.branch(0x6000, 'detect_done')
s.label('detect_ym')
# Chemin YM2149 : restaurer le vecteur bus error (atteint soit par octet
# différent, soit par le handler — dans les deux cas le vecteur est encore
# installé ici ; la restauration est idempotente).
s.move_l_pcrel('old_buserr', 0)             # move.l old_buserr(pc),d0
s.w(0x21c0); s.w(0x0008)                    # move.l d0,$8.w
s.store_b_imm_pcrel(0,'chip_flag')          # chip flag: YM2149 (memoire)
s.cconws('msg_ym')
s.label('detect_done')
# --- Handler de bus error temporaire (le flux normal le contourne) ---
s.branch(0x6000, 'after_buserr_handler')
s.label('buserr_handler')
# Entré par exception : la pile pointe dans le frame d'exception 68000.
# On abandonne ce frame en restaurant la pile sauvegardée avant la sonde,
# puis on saute au chemin YM2149 (qui restaure le vecteur). d0/a0 écrasés.
s.lea('saved_sp', 0)                        # lea saved_sp(pc),a0
s.w(0x2010)                                 # move.l (a0),d0
s.w(0x2e40)                                 # movea.l d0,sp
s.rel(0x4eba, 'detect_ym')                  # jmp detect_ym(pc)
s.label('after_buserr_handler')

# Configure MIDI 6850: master reset, then 8N1 at /16, RX IRQ disabled.
s.w(0x13fc); s.w(0x03); s.l(0x00fffc04)
s.w(0x13fc); s.w(0x15); s.l(0x00fffc04)
s.movq(0,1)
for idx in (8,9,10): s.ym_write(idx)   # mute all channel volumes
s.ym_select(7)
s.w(0x1239); s.l(0x00ff8800)       # read YM mixer register
# v6: enable tone A+B+C (bits 0-2 = 0), keep noise disabled (bits 3-5 = 1)
# and port bits (6-7). v5 enabled tone A only ($3E); the unison feature
# needs all three tone channels. Silence still comes from volume = 0,
# exactly like v5, so the mixer is never touched again after init.
s.andb(0xc0,1); s.orib(0x38,1)
s.ym_write(7)

# ============================ MIDI parser (v5, unchanged) ============
s.label('loop')
s.w(0x1039); s.l(0x00fffc04)       # move.b $fffc04,d0
s.w(0x0800); s.w(0)               # btst #0,d0 (RX ready)
s.branch(0x6700,'loop')           # BEQ
s.w(0x1039); s.l(0x00fffc06)       # move.b $fffc06,d0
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

# ============================ Note On (v6) ============================
# d6.b = note, d0.b = velocity. Range 48..84 (v5). Velocity 0 -> Note Off.
s.label('note_on')
s.testb(0)
s.branch(0x6700,'note_off')           # velocity zero -> note off
s.movb(6,0)
s.andw(0x00ff,0)                      # clear high bits of D0 (v3 fix)
s.cmpb(48,0); s.branch(0x6500,'loop')  # BCS/BLO
s.cmpb(84,0); s.branch(0x6200,'loop')  # BHI
# Retrigger: kill an existing entry for this note first (no duplicate
# note numbers in the table, no orphan voice at Note Off).
s.bsr('find_slot_by_note')            # d6 = note -> d0.w = slot ou -1
s.testw(0)
s.branch(0x6b00,'no_existing')        # BMI
s.bsr('kill_slot')                    # d0.w = slot
s.label('no_existing')
s.bsr('alloc_slot')                   # -> d0.w = free slot (garanti)
s.movw(0,7)                           # d7 = slot
s.lea('cur_slot',0); s.w(0x1087)      # cur_slot = d7.b   (move.b d7,(a0))
s.lea('note_active',0)
s.move_b_imm_ind(1,0,7)               # note_active[slot] = 1
s.lea('note_number',0)
s.move_b_ind_st(6,0,7)               # note_number[slot] = d6
s.lea('note_main',0)
s.move_b_imm_ind(0xff,0,7)           # note_main[slot] = $FF
s.lea('note_dup',0)
s.move_b_imm_ind(0xff,0,7)           # note_dup[slot] = $FF
# note_age[slot] = ++age_ctr
s.lea('age_ctr',0)
s.w(0x3210)                           # move.w (a0),d1 (0x3210 = d1 ; 0x3010 serait d0)
s.addq_w(1,1)
s.w(0x3081)                           # move.w d1,(a0)
s.movw(7,2)                           # d2 = slot
s.add_w(2,2)                          # d2 = slot*2 (word table index)
s.lea('note_age',0)
s.move_w_ind_st(1,0,2)               # note_age[slot] = d1
# cur_period = period_table[(note-48)*2]
s.movb(6,0)
s.andw(0x00ff,0)
s.subi_w(48,0)
s.add_w(0,0)
s.lea('period_table',0)
s.w(0x3230); s.w(0x0000)              # move.w (a0,d0.w),d1 (v5 pattern)
s.lea('cur_period',0)
s.w(0x3081)                           # move.w d1,(a0)
# Allocation selon le mode unison
s.move_b_pcrel('unison_on',0)
s.testb(0)
s.branch(0x6700,'no_mono')            # unison off -> mono (v5)
s.store_b_imm_pcrel(0,'cur_role')     # rôle main
s.bsr('alloc_voice_auto')
s.store_b_imm_pcrel(1,'cur_role')     # rôle dup
s.bsr('alloc_voice_auto')
s.branch(0x6000,'no_echo')
s.label('no_mono')
s.bsr('alloc_voice_mono')             # voix A forcée (comportement v5)
s.label('no_echo')
s.cconout(ord('N'))                   # console echo: note on
s.branch(0x6000,'loop')

# ============================ Note Off (v6) ===========================
# d6.b = note. Libère les DEUX voix de la note atomiquement (kill_slot).
# Note inconnue (jamais jouée ou déjà tuée par un vol) : ignoré, pas d'écho.
s.label('note_off')
s.bsr('find_slot_by_note')
s.testw(0)
s.branch(0x6b00,'loop')               # BMI: not found -> ignore
s.bsr('kill_slot')
s.cconout(ord('-'))                   # console echo: note off
s.branch(0x6000,'loop')

# ============================ Control Change (v6) =====================
# d6 = CC number, d0 = value (0-127). Chip flag lu en memoire (chip_flag).
# CC 102/103 (unison/detune) are PURE SOFTWARE: they work on a plain
# YM2149 as well and touch no extension register. The AT2150 filter CCs
# (7/71/74/75/76) stay ignored unless an AT2150A was detected, like v5.
# Any other CC is ignored with no side effect.
s.label('cc')
s.cmpb(102,6); s.branch(0x6700,'cc_unison')
s.cmpb(103,6); s.branch(0x6700,'cc_detune')
s.move_b_pcrel('chip_flag',1)               # d1 (d0 = valeur du CC, preserve)
s.testb(1); s.branch(0x6700,'loop')         # beq: no AT2150 -> ignore
s.cmpb(7,6);  s.branch(0x6700,'cc_vol')
s.cmpb(74,6); s.branch(0x6700,'cc_cutoff')
s.cmpb(71,6); s.branch(0x6700,'cc_res')
s.cmpb(75,6); s.branch(0x6700,'cc_mode')
s.cmpb(76,6); s.branch(0x6700,'cc_en')
s.branch(0x6000,'loop')
# --- CC 102: unison on/off (<64 = off, >=64 = on) ---
# No register write here: held notes keep their voices, only subsequent
# Note Ons follow the new mode (mission requirement).
s.label('cc_unison')
s.cmpb(64,0); s.branch(0x6500,'cu_off')     # value < 64 -> off
s.movq(1,1)
s.branch(0x6000,'cu_store')
s.label('cu_off')
s.movq(0,1)
s.label('cu_store')
s.lea('unison_on',0)
s.w(0x1081)                                 # move.b d1,(a0)
s.branch(0x6000,'loop')
# --- CC 103: detune depth 0..127 -> 0..50 cents (LUT index) ---
# Stored raw; applied to NEW notes only (documented choice).
s.label('cc_detune')
s.lea('detune_cc',0)
s.w(0x1080)                                 # move.b d0,(a0)
s.branch(0x6000,'loop')

# --- AT2150A filter CCs (v7: fenêtre MMIO $FF8900, MOVE.B directs) ---
# Registres AT2150 dans la fenêtre MMIO indépendante (spec rev 0.2 4.3) :
#   CTRL $FF8904 (EN bit0, MODE bits2:1), CUTOFF $FF8906, RESONANCE $FF8908,
#   VOLUME $FF890C. Plus aucun accès via les selecteurs YM $FF8800/$FF8802.
s.label('cc_vol')
# VOLUME is 7-bit (0..127): write the CC value directly.
# gain = v/64 ; 64 = unity, 0 = silence, 127 ≈ +6 dB.
s.mmio_write(0, REG_VOLUME)                   # move.b d0,$FF890C
s.branch(0x6000,'loop')
s.label('cc_cutoff')
# CUTOFF is 7-bit (0..127): write the CC value directly, no scaling.
s.mmio_write(0, REG_CUTOFF)                   # move.b d0,$FF8906
s.branch(0x6000,'loop')
s.label('cc_res')
s.w(0xe608)                                   # lsr.b #3,d0 (0-127 -> 0-15)
s.mmio_write(0, REG_RESONANCE)                # move.b d0,$FF8908
s.branch(0x6000,'loop')
s.label('cc_mode')
s.cmpb(43,0); s.branch(0x6500,'cc_mode_lp')   # value < 43 -> LP
s.cmpb(85,0); s.branch(0x6500,'cc_mode_bp')   # value < 85 -> BP
s.movq(4,2)                                   # HP: mode 2 << 1 = 4
s.branch(0x6000,'cc_mode_write')
s.label('cc_mode_bp')
s.movq(2,2)                                   # BP: mode 1 << 1 = 2
s.branch(0x6000,'cc_mode_write')
s.label('cc_mode_lp')
s.movq(0,2)                                   # LP: mode 0
s.label('cc_mode_write')
# Read-modify-write CTRL (spec 4.4/4.11) : préserve EN, ne reset pas les
# intégrateurs au changement de MODE.
s.mmio_read(1, REG_CTRL)                      # move.b $FF8904,d1
s.w(0x0201); s.w(0x00f9)                      # andi.b #$f9,d1 (clear MODE bits)
s.w(0x8202)                                   # or.b d2,d1 (set new MODE)
s.mmio_write(1, REG_CTRL)                     # move.b d1,$FF8904
s.branch(0x6000,'loop')
s.label('cc_en')
# Read-modify-write CTRL : préserve MODE (spec 4.11).
s.mmio_read(1, REG_CTRL)                      # move.b $FF8904,d1
s.cmpb(64,0); s.branch(0x6500,'cc_en_off')    # value < 64 -> bypass
s.w(0x0001); s.w(0x0001)                      # ori.b #$01,d1 (EN=1)
s.branch(0x6000,'cc_en_write')
s.label('cc_en_off')
s.w(0x0201); s.w(0x00fe)                      # andi.b #$fe,d1 (EN=0)
s.label('cc_en_write')
s.mmio_write(1, REG_CTRL)                     # move.b d1,$FF8904
s.branch(0x6000,'loop')

# ============================ Allocator subroutines (v6) ==============
# Conventions: d4-d6 preserved (parser MIDI); d0-d3, d7, a0-a1 clobbered.

# find_free_voice -> d0.w = voice 0..2, or -1 if none
s.label('find_free_voice')
s.lea('voice_owner',0)
s.movq(0,0)
s.label('ffv_loop')
s.cmpi_b_ind(0xff,0,0)                 # cmpi.b #$FF,(a0,d0.w)
s.branch(0x6700,'ffv_done')
s.addq_w(1,0)
s.cmpw(3,0)
s.branch(0x6600,'ffv_loop')
s.movq(-1,0)
s.label('ffv_done')
s.rts()

# find_slot_by_note: d6.b = note -> d0.w = slot 0..3, or -1
s.label('find_slot_by_note')
s.lea('note_active',0)
s.lea('note_number',1)
s.movq(0,0)
s.label('fsbn_loop')
s.tst_b_ind(0,0)                       # tst.b (a0,d0.w)
s.branch(0x6700,'fsbn_next')
s.cmp_b_ind(1,0,6)                     # cmp.b (a1,d0.w),d6
s.branch(0x6700,'fsbn_done')
s.label('fsbn_next')
s.addq_w(1,0)
s.cmpw(4,0)
s.branch(0x6600,'fsbn_loop')
s.movq(-1,0)
s.label('fsbn_done')
s.rts()

# alloc_slot -> d0.w = free slot (guaranteed: <=3 active notes + incoming)
s.label('alloc_slot')
s.lea('note_active',0)
s.movq(0,0)
s.label('as_loop')
s.tst_b_ind(0,0)
s.branch(0x6700,'as_done')
s.addq_w(1,0)
s.cmpw(4,0)                            # borne défensive
s.branch(0x6600,'as_loop')
s.movq(0,0)                            # défensif (ne devrait jamais arriver)
s.label('as_done')
s.rts()

# release_voice: d0.b = voice. Bookkeeping + YM mute (volume 8+v <- 0).
s.label('release_voice')
s.andw(0x00ff,0)                       # d0.b = voix -> mot propre (index)
s.lea('voice_owner',0)
s.move_b_imm_ind(0xff,0,0)             # voice_owner[v] = $FF
s.movb(0,1)
s.addi_b(8,1)                          # d1 = 8+v (volume register)
s.move_b_abs(1,0x00ff8800)             # select volume register
s.move_b_imm_abs(0,0x00ff8802)         # volume = 0
s.rts()

# kill_slot: d0.w = slot. Releases main AND dup voices atomically (with
# YM mute), then clears the slot. No orphan voice can survive a Note Off.
s.label('kill_slot')
s.movw(0,7)                            # d7 = slot
s.lea('note_main',0)
s.move_b_ind(0,7,0)                    # d0 = note_main[slot]
s.cmpb(0xff,0)
s.branch(0x6700,'ks_dup')
s.bsr('release_voice')
s.label('ks_dup')
s.lea('note_dup',0)
s.move_b_ind(0,7,0)                    # d0 = note_dup[slot]
s.cmpb(0xff,0)
s.branch(0x6700,'ks_clear')
s.bsr('release_voice')
s.label('ks_clear')
s.lea('note_main',0)
s.move_b_imm_ind(0xff,0,7)
s.lea('note_dup',0)
s.move_b_imm_ind(0xff,0,7)
s.lea('note_active',0)
s.move_b_imm_ind(0,0,7)
s.rts()

# detach_voice: d0.b = voice -> d0.b = voice (preserved).
# Bookkeeping ONLY (no YM write): removes the voice from its owner.
# - voice was the dup  -> owner keeps its main (note_dup <- $FF)
# - voice was the main -> owner is PROMOTED on its dup if it has one,
#   otherwise the note dies (note_active <- 0). Never an orphan voice.
# PIEGE 68000 : move.b ne charge que l'octet bas (bits 8-31 preserves,
# comportement reel du 68000, fidelement emule). Tout registre charge par
# un move.b et utilise ensuite comme index (a0,dN.w) DOIT avoir son mot
# nettoye par and.w #$FF,dN, sinon l'index vaut stale<<8 | valeur.
s.label('detach_voice')
s.movb(0,7)                            # d7 = voice
s.andw(0x00ff,7)                       # mot propre pour l'index (a0,d7.w)
s.lea('voice_owner',0)
s.move_b_ind(0,7,1)                    # d1 = owner slot
s.andw(0x00ff,1)                       # mot propre pour l'index (a0,d1.w)
s.move_b_imm_ind(0xff,0,7)             # voice_owner[v] = $FF
s.lea('note_main',0)
s.cmp_b_ind(0,1,7)                     # cmp.b (a0,d1.w),d7 : v == main ?
s.branch(0x6700,'dv_ismain')
s.lea('note_dup',0)
s.move_b_imm_ind(0xff,0,1)             # note_dup[slot] = $FF
s.branch(0x6000,'dv_exit')
s.label('dv_ismain')
s.move_b_imm_ind(0xff,0,1)             # note_main[slot] = $FF
s.lea('note_dup',0)
s.move_b_ind(0,1,2)                    # d2 = note_dup[slot]
s.cmpb(0xff,2)
s.branch(0x6700,'dv_die')
s.lea('note_main',0)
s.move_b_ind_st(2,0,1)                 # promotion: note_main[slot] = d2
s.lea('note_dup',0)
s.move_b_imm_ind(0xff,0,1)             # note_dup[slot] = $FF
s.branch(0x6000,'dv_exit')
s.label('dv_die')
s.lea('note_active',0)
s.move_b_imm_ind(0,0,1)                # note_active[slot] = 0 (note meurt)
s.label('dv_exit')
s.movb(7,0)                            # restaure la voix dans d0.b
s.andw(0x00ff,0)                       # mot propre
s.rts()

# steal_voice -> d0.b = voice (detached, now free).
# Policy (see MIDISYN-UNISON-NOTES.md): take the OLDEST active note
# (excluding the note being allocated, cur_slot) and take its DUP voice
# if it has one, otherwise its MAIN voice.
s.label('steal_voice')
s.lea('note_active',0)
s.lea('note_age',1)
s.move_b_pcrel('cur_slot',7)           # d7 = cur_slot
s.movq(-1,0)                           # meilleur slot = -1
s.move_w_imm(0xffff,1)                 # meilleur âge = max
s.movq(0,2)                            # i = 0
s.label('sv_loop')
s.tst_b_ind(0,2)                       # note_active[i] ?
s.branch(0x6700,'sv_next')
s.w(0xb407)                            # cmp.b d7,d2 (i == cur_slot ?)
s.branch(0x6700,'sv_next')
s.movw(2,3)                            # d3 = i
s.add_w(3,3)                           # d3 = i*2 (word table)
s.move_w_ind(1,3,3)                    # d3 = note_age[i]
s.w(0xb641)                            # cmp.w d1,d3 (d3 - d1)
s.branch(0x6400,'sv_next')             # BHS (NON signe) : âge >= meilleur -> suivant
                                       # (BGE signé serait faux : 0xFFFF = -1 signé)
s.movw(3,1)                            # meilleur âge = d3
s.movw(2,0)                            # meilleur slot = i
s.label('sv_next')
s.addq_w(1,2)
s.cmpw(4,2)
s.branch(0x6600,'sv_loop')
s.cmpw(0xffff,0)                       # aucun candidat ? (défensif)
s.branch(0x6600,'sv_got')
s.movq(0,0)
s.label('sv_got')
s.lea('note_dup',0)
s.move_b_ind(0,0,1)                    # d1 = note_dup[slot]
s.cmpb(0xff,1)
s.branch(0x6600,'sv_havedup')
s.lea('note_main',0)
s.move_b_ind(0,0,1)                    # d1 = note_main[slot]
s.label('sv_havedup')
s.movb(1,0)                            # d0 = voix choisie
s.bsr('detach_voice')                  # détache (préserve d0.b)
s.rts()

# claim_voice: d0.b = voice, d1.b = role (0=main, 1=dup).
# cur_slot and cur_period must be set. Writes the YM registers:
# period (2v/2v+1) and volume (8+v <- 15). Step 1: dup period = main
# period (perfect unison); step 2 applies the detune LUT for role=dup.
s.label('claim_voice')
s.movb(0,7)                            # d7 = voix
s.andw(0x00ff,7)                       # mot propre (index (a0,d7.w))
s.movb(1,2)                            # d2 = rôle
s.lea('voice_owner',0)
s.move_b_pcrel('cur_slot',3)           # d3 = cur_slot
s.andw(0x00ff,3)                       # mot propre (index (a0,d3.w))
s.move_b_ind_st(3,0,7)                 # voice_owner[v] = cur_slot
s.testb(2)
s.branch(0x6600,'cv_dup')
s.lea('note_main',0)
s.move_b_ind_st(7,0,3)                 # note_main[cur_slot] = v
s.branch(0x6000,'cv_period')
s.label('cv_dup')
s.lea('note_dup',0)
s.move_b_ind_st(7,0,3)                 # note_dup[cur_slot] = v
s.label('cv_period')
s.move_w_pcrel('cur_period',1)         # d1 = période de base
# Étape 2 : DETUNE sur la voix dupliquée uniquement (rôle d2 != 0).
# p2 = (p × facteur_Q15[detune_cc] + 16384) >> 15 — mulu.w + shifts, aucun
# flottant, aucune division au Note On. CC103 = 0 -> facteur 32768 = 2^15
# -> p2 = p exactement (unisson parfait). Cents positifs = dup plus GRAVE
# (période plus longue). Appliqué aux NOUVELLES notes uniquement.
s.testb(2)
s.branch(0x6700,'cv_main_period')      # BEQ: rôle main -> période inchangée
s.move_b_pcrel('detune_cc',0)          # d0.b = index LUT (0..127)
s.andw(0x00ff,0)                       # mot propre (index .w)
s.add_w(0,0)                           # d0 = index × 2 (table de mots)
s.lea('detune_lut',0)
s.move_w_ind(0,0,0)                    # d0 = facteur Q15
s.mulu(0,1)                            # d1 = p × facteur (résultat 32 bits)
s.w(0x0681); s.w(0x0000); s.w(0x4000)  # addi.l #16384,d1 (arrondi)
s.w(0xe089)                            # lsr.l #8,d1
s.w(0xee89)                            # lsr.l #7,d1  (>> 15 au total)
s.label('cv_main_period')
s.movb(7,0)
s.add_b(0,0)                           # d0 = 2v (registre période lo)
s.move_b_abs(0,0x00ff8800)             # select 2v
s.move_b_abs(1,0x00ff8802)             # période lo
s.lsr_w(8,1)                           # d1 = période hi
s.addq_b(1,0)                          # d0 = 2v+1
s.move_b_abs(0,0x00ff8800)             # select 2v+1
s.move_b_abs(1,0x00ff8802)             # période hi (YM masque 4 bits)
s.movb(7,0)
s.addi_b(8,0)                          # d0 = 8+v (volume)
s.move_b_abs(0,0x00ff8800)             # select 8+v
s.move_b_imm_abs(15,0x00ff8802)        # volume = 15
s.rts()

# alloc_voice_auto: cur_role set (0=main, 1=dup). Finds a free voice,
# else steals one (oldest note policy), then claims it.
s.label('alloc_voice_auto')
s.bsr('find_free_voice')
s.testw(0)
s.branch(0x6a00,'ava_got')             # BPL: voix libre trouvée
s.bsr('steal_voice')
s.label('ava_got')
s.move_b_pcrel('cur_role',1)
s.bsr('claim_voice')
s.rts()

# alloc_voice_mono: unison off -> channel A forced (exact v5 behaviour).
# If voice A belongs to a table note, that note undergoes the standard
# loss rules (dup lost / promotion / death) via detach_voice.
s.label('alloc_voice_mono')
s.lea('voice_owner',0)
s.w(0x1010)                            # move.b (a0),d0
s.cmpb(0xff,0)
s.branch(0x6700,'avm_free')
s.movq(0,0)
s.bsr('detach_voice')                  # détache la voix A de son proprio
s.label('avm_free')
s.movq(0,0)                            # voix A
s.movq(0,1)                            # rôle main
s.bsr('claim_voice')
s.rts()

# ============================ Data ====================================
# Period table (v5): period = round(2 MHz / (16 * f(note))).
s.dw('period_table', [
    round(2_000_000 / (16 * 440 * 2 ** ((note-69)/12)))
    for note in range(48,85)
])

# Detune LUT (v6 étape 2): 128 facteurs Q15, facteur[v] = round(2^15 × 2^((v×50/127)/1200)).
# v=0 -> 32768 exactement (unisson parfait) ; v=127 -> 50 cents.
# Générée à la construction, aucun calcul trigonométrique au Note On.
s.dw('detune_lut', [
    round(32768 * 2 ** ((v * 50 / 127) / 1200))
    for v in range(128)
])

# v6 state variables (initialized image data, PC-relative access).
s.db('chip_flag', [0])                # 0=YM2149, 1=AT2150A (detection)
# v8 : sonde cookie protegee par gestionnaire de bus error (arbitrage 20/12/2026).
s.align()
s.label('old_buserr'); s.l(0)         # vecteur bus error ($08) sauvegarde
s.label('saved_sp'); s.l(0)           # pile sauvegardee avant la sonde
s.db('unison_on', [0])                 # CC102: 0=off (défaut), 1=on
s.db('detune_cc', [0])                 # CC103: index LUT 0..127
s.db('cur_slot', [0])                  # slot en cours d'allocation
s.db('cur_role', [0])                  # rôle en cours (0=main, 1=dup)
s.dw('cur_period', [0])                # période de base de la note
s.db('voice_owner', [0xff,0xff,0xff])  # slot proprio de chaque voix
s.db('note_active', [0,0,0,0])
s.db('note_number', [0,0,0,0])
s.db('note_main', [0xff,0xff,0xff,0xff])
s.db('note_dup', [0xff,0xff,0xff,0xff])
s.dw('note_age', [0,0,0,0])            # âge de déclenchement par note
s.dw('age_ctr', [0])                   # compteur d'âges

# Strings (even-aligned, PC-relative).
s.string('msg_welcome', b'MiST Sound Station MIDISYN - MIDI to PSG\r\nCC102=unison on/off CC103=detune\r\n')
s.string('msg_ym', b'YM2149 detected\r\n')
s.string('msg_at2150', b'AT2150A detected (resonant filter)\r\nCC7=vol CC74=cutoff CC71=reso CC75=mode CC76=on/off\r\n')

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
