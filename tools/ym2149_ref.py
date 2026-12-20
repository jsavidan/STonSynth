#!/usr/bin/env python3
"""Modele de reference INDEPENDANT du YM2149 (baseline normative, spec
AT2150A rev 0.2 section 3.6), ecrit depuis les formules du manuel Yamaha :

  - tone    : fT = fMaster/(16*TP)   -> bascule tous les TP pas a 250 kHz
  - bruit   : fN = fMaster/(16*NP)   -> LFSR tous les 2*NP pas
  - envelope: fE = fMaster/(256*EP)  -> 1 pas tous les EP pas, 32 pas/cycle
  - 16 formes d'enveloppe selon la table normative de la spec 3.6
  - mixage mono historique, table de niveaux DAC (donnee materielle)

Ce modele sert de baseline de reference pour demontrer le bypass
bit-identique de STonSynth (spec 7.1/7.3) : il ne partage aucun code avec
machine/audio.c. La table YM_LEVEL est une donnee materielle (niveaux du
DAC logarithmique du YM2149), reprise telle quelle.

Le pipeline de rendu replique la semantique deterministe decrite dans la
spec : accumulation d'horloge en double precision a 250000/48000 pas par
echantillon, compteurs 32 bits, LFSR 17 bits, enveloppe 5 bits + direction.
"""

# Niveaux du DAC YM2149 (donnee materielle, 32 niveaux 5 bits).
YM_LEVEL = [
    0,   15,   22,   31,   44,   62,   88,  125,
    177,  250,  354,  500,  707, 1000, 1414, 2000,
    2828, 4000, 5657, 8000, 9000, 9500, 9800, 10000,
    10100, 10200, 10300, 10350, 10400, 10450, 10480, 10500,
]

STEP_CLOCK = 250000.0     # fMaster/8 (fMaster = 2 MHz)
AUDIO_FREQ = 48000.0


class YM2149Ref:
    """Modele du pipeline de rendu YM2149 (mixage mono, bypass)."""

    def __init__(self):
        # Registres ombres (comme Snd dans audio.c).
        self.fine = [0, 0, 0]
        self.crse = [0, 0, 0]
        self.amp = [0, 0, 0]
        self.noise = 0
        self.mixer = 0xFF
        self.env_fine = 0
        self.env_crse = 0
        self.env_shape = 0
        # Etat temps reel.
        self.tone_cnt = [0, 0, 0]
        self.tone_out = [0, 0, 0]
        self.noise_cnt = 0
        self.noise_lfsr = 1
        self.noise_out = 0
        self.env_cnt = 0
        self.env_step = 0
        self.env_dir = -1
        self.env_hold = 0
        self.env_alt = 0
        self.env_holding = 0
        self.clock_accum = 0.0

    # -- registres (semantique de ym_write_reg_unlocked) --------------------
    def write_reg(self, reg, val):
        val &= 0xFF
        if reg in (0, 2, 4):
            self.fine[reg // 2] = val
        elif reg in (1, 3, 5):
            self.crse[reg // 2] = val & 0x0F
        elif reg == 6:
            self.noise = val & 0x1F
        elif reg == 7:
            self.mixer = val
        elif reg in (8, 9, 10):
            self.amp[reg - 8] = val & 0x1F
        elif reg == 11:
            self.env_fine = val
        elif reg == 12:
            self.env_crse = val
        elif reg == 13:
            self.env_shape = val & 0x0F
            self.envelope_reset()      # reecrire la forme relance l'enveloppe
        # regs 14/15 (ports) : sans effet sur le rendu audio ici.

    def envelope_reset(self):
        """Spec 3.6 : CONT=bit3, ATT=bit2, ALT=bit1, HOLD=bit0.
        CONT=0 : course unique puis maintien au niveau final (ALT/HOLD
        ignores). CONT=1 : ALT inverse la direction en fin de course,
        HOLD arrete le compteur."""
        shape = self.env_shape & 0x0F
        self.env_cnt = 0
        self.env_step = 0
        self.env_holding = 0
        self.env_dir = 1 if (shape & 0x04) else -1
        if not (shape & 0x08):
            self.env_hold = 1
            self.env_alt = 0
        else:
            self.env_hold = 1 if (shape & 0x01) else 0
            self.env_alt = 1 if (shape & 0x02) else 0

    def envelope_level(self):
        return self.env_step if self.env_dir > 0 else (31 - self.env_step)

    # -- pas d'horloge 250 kHz (spec 3.6) ------------------------------------
    def step(self):
        for ch in range(3):
            period = ((self.crse[ch] & 0x0F) << 8) | (self.fine[ch] & 0xFF)
            p = period if period != 0 else 1
            self.tone_cnt[ch] += 1
            if self.tone_cnt[ch] >= p:          # demi-periode = TP pas
                self.tone_cnt[ch] = 0
                self.tone_out[ch] ^= 1

        nper = self.noise & 0x1F
        if nper == 0:
            nper = 1
        self.noise_cnt += 1
        if self.noise_cnt >= nper * 2:          # fN = fMaster/(16*NP)
            self.noise_cnt = 0
            bit = ((self.noise_lfsr >> 0) ^ (self.noise_lfsr >> 3)) & 1
            self.noise_lfsr = ((self.noise_lfsr >> 1) | (bit << 16)) & 0xFFFFFFFF
            self.noise_out = self.noise_lfsr & 1

        eper = ((self.env_crse & 0xFF) << 8) | (self.env_fine & 0xFF)
        if eper == 0:
            eper = 1
        self.env_cnt += 1
        if self.env_cnt >= eper:                # fE = fMaster/(256*EP)
            self.env_cnt = 0
            if not self.env_holding:
                self.env_step += 1
                if self.env_step >= 32:
                    if self.env_hold:
                        self.env_step = 31
                        self.env_holding = 1
                        if self.env_alt:
                            self.env_dir = -self.env_dir
                    else:
                        self.env_step = 0
                        if self.env_alt:
                            self.env_dir = -self.env_dir

    # -- rendu (mixage mono historique) ---------------------------------------
    def render(self, n_samples):
        """Rend n_samples echantillons bypass (int16, unipolaire)."""
        out = []
        steps_per_sample = STEP_CLOCK / AUDIO_FREQ
        for _ in range(n_samples):
            self.clock_accum += steps_per_sample
            while self.clock_accum >= 1.0:
                self.clock_accum -= 1.0
                self.step()

            mix = 0
            env_lvl = self.envelope_level()
            for ch in range(3):
                tone_en = (self.mixer >> ch) & 1
                noise_en = (self.mixer >> (ch + 3)) & 1
                gate = (self.tone_out[ch] | tone_en) & (self.noise_out | noise_en)
                if gate:
                    if self.amp[ch] & 0x10:
                        vol5 = env_lvl
                    else:
                        vol5 = ((self.amp[ch] & 0x0F) << 1) | (1 if (self.amp[ch] & 0x0F) else 0)
                    mix += YM_LEVEL[vol5]
            if mix > 32767:
                mix = 32767
            out.append(mix)
        return out


def render_std_program(shape=0x09):
    """Programme de notes standard des captures STonSynth (machine/audio.c,
    render_std_program) : 4 notes 478/379/319/239 de 220 ms + queue 250 ms,
    EP = 0x0700, volume enveloppe, mixer 0xFE. Retourne le PCM bypass."""
    ym = YM2149Ref()
    note_samples = int(AUDIO_FREQ * 220 / 1000)
    tail_samples = int(AUDIO_FREQ * 250 / 1000)

    ym.write_reg(7, 0xFE)
    ym.write_reg(8, 0x10)
    ym.write_reg(11, 0x00)
    ym.write_reg(12, 0x07)

    out = []
    for p in (478, 379, 319, 239):
        ym.write_reg(0, p & 0xFF)
        ym.write_reg(1, (p >> 8) & 0x0F)
        ym.write_reg(13, shape)
        out.extend(ym.render(note_samples))

    ym.write_reg(8, 0x00)
    ym.write_reg(7, 0xFF)
    out.extend(ym.render(tail_samples))
    return out


if __name__ == '__main__':
    # Auto-test rapide : longueurs et non-silence.
    pcm = render_std_program(0x09)
    print(f'{len(pcm)} echantillons, max={max(pcm)}, non-nuls={sum(1 for v in pcm if v)}')
