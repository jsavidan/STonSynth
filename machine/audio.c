/*
 * audio.c - AT2150A (YM2149 PSG + Shared Resonant SVF TPT Filter) with SDL2 output
 *
 * Taken from STonX (C) 1994-1997 Marinos Yannikos & Martin D. Griffiths
 * Modified for STonC (C) 1998-2002 Laurent Vogel
 * YM2149 synthesis, SDL2 backend & AT2150A prototype added for STonSynth
 * Covered by the GPL version 2 or later; see COPYING for details
 */

#ifdef STONSYNTH_HAS_SDL2
#include <SDL.h>
#endif
#include "mem.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <math.h>
#include "utils.h"
#include "io.h"  /* write_parallel() */
#include "at2150.h"

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

extern int snd_porta;   /* defined in fdc.c */


/* Q2.30 signed fixed-point constants (spec AT2150A rev 0.2, section 5.6,
 * decision 2 figee) : 30 bits fractionnaires, partie entiere de 2 bits +
 * signe, plage [-4 ; +4-2^-30] (±3,9999998). Stockage sur 64 bits (33 bits
 * sont necessaires). Remplace le Q1.23 de la rev 0.1 (Q23_MAX ≈ 0,99999988),
 * incapable de representer k = 2 (RESONANCE = 0) ni le gain VOLUME max
 * ≈ x1,98 sans saturation. */
#define Q30_SHIFT              30
#define Q30_ONE                (1LL << Q30_SHIFT)        /* 2^30 = 1,0 */
#define Q30_MAX                (4LL * Q30_ONE - 1)       /*  4 - 2^-30 */
#define Q30_MIN                (-4LL * Q30_ONE)          /* -4 */

/* Note: Fs = 48000 Hz per AT2150A spec section 5.1 */
#define YM_CLOCK               2000000.0
#define YM_STEP_CLOCK          (YM_CLOCK / 8.0)         /* 250 kHz */
#define AUDIO_FREQ             48000

typedef struct {
    /* Shadow registers written by 68000 / host */
    uint8_t ctrl;
    uint8_t cutoff;
    uint8_t resonance;
    uint8_t volume;

    /* Previous EN state to detect 0->1 transition */
    uint8_t prev_en;

    /* STATUS.CLIP sticky (spec rev 0.2 section 4.5) : positionne a 1 des
     * qu'une saturation arithmetique se produit sur le chemin filtre,
     * reste a 1 jusqu'a la lecture de STATUS qui l'auto-efface. */
    uint8_t clip;

    /* SVF TPT integrator states in Q2.30 (int64, spec 5.6) */
    int64_t ic1eq;
    int64_t ic2eq;
} AT2150_State;

static AT2150_State at2150_state;

/* Machine configuration: is the AT2150A (instead of a plain YM2149) fitted?
 * Spec rev 0.2: this NEVER changes the behaviour of the historical YM ports
 * $FF8800/$FF8802 (selectors always wrap to 4 bits, section 3.1). It gates
 * the independent MMIO window $FF8900 only (section 4.1: without an AT2150,
 * reads return 0 and writes are ignored, never a bus error).
 * Toggle from the shell with "at2150 present on|off". */
int at2150_present = 1;

#ifdef STONSYNTH_HAS_SDL2

/* Precomputed LUTs in Q2.30 (no trig/div in realtime audio callback).
 * CUTOFF is 7-bit (0..127) per AT2150A spec rev 0.2 section 5.2.
 * Stockage int64 : la plage Q2.30 (±4) exige 33 bits (spec 5.6). */
static int64_t svf_lut_a1[128][16];
static int64_t svf_lut_a2[128][16];
static int64_t svf_lut_a3[128][16];
static int64_t svf_lut_k[16];
static int     svf_luts_ready = 0;

static FILE *at2150_pcm_dump = NULL;

/* Saturation à la plage Q2.30 SANS signalement CLIP : utiliee pour le
 * stockage des LUT (valeurs par construction dans la plage, spec 5.6). */
static inline int64_t clamp_q30(int64_t v)
{
    if (v > Q30_MAX) return Q30_MAX;
    if (v < Q30_MIN) return Q30_MIN;
    return v;
}

/* Saturation à la plage Q2.30 SUR LE CHEMIN FILTRÉ : positionne STATUS.CLIP
 * (sticky, spec rev 0.2 sections 4.5 et 5.6). */
static inline int64_t sat_q30(int64_t v)
{
    if (v > Q30_MAX) { at2150_state.clip = 1; return Q30_MAX; }
    if (v < Q30_MIN) { at2150_state.clip = 1; return Q30_MIN; }
    return v;
}

/* Multiplication Q2.30 (spec 5.6 figee) : operandes 64 bits, produit etendu
 * (128 bits sur l'hote — a qualifier cote FPGA en M3, spec section 9),
 * decalage de 30 bits par DIVISION ENTIERE (troncature vers zero, pas
 * decalage arithmetique), puis saturation a la plage Q2.30 avec CLIP. */
static inline int64_t mul_q30(int64_t a, int64_t b)
{
    __int128 prod = (__int128)a * (__int128)b;
    return sat_q30((int64_t)(prod / Q30_ONE));
}

static void at2150_init_luts(void)
{
    if (svf_luts_ready) return;

    const double fs = (double)AUDIO_FREQ;
    const double ratio = 12000.0 / 40.0;
    const double one = (double)Q30_ONE;   /* 2^30 */

    for (int r = 0; r < 16; r++) {
        double Q = 0.5 + 3.5 * ((double)r / 15.0);
        double k = 1.0 / Q;
        /* k = 2,000 a r=0 : representable exactement en Q2.30 (plage ±4),
         * sans saturation (spec 5.3/5.6, decision 2). Stockage au plus
         * proche (llround), spec 5.6. */
        svf_lut_k[r] = clamp_q30((int64_t)llround(k * one));

        for (int c = 0; c < 128; c++) {
            /* Spec 5.2: fc(c) = 40 * (12000/40)^(c/127), c in [0,127] */
            double fc = 40.0 * pow(ratio, (double)c / 127.0);
            double g  = tan((M_PI * fc) / fs);
            double a1 = 1.0 / (1.0 + g * (g + k));
            double a2 = g * a1;
            double a3 = g * a2;

            svf_lut_a1[c][r] = clamp_q30((int64_t)llround(a1 * one));
            svf_lut_a2[c][r] = clamp_q30((int64_t)llround(a2 * one));
            svf_lut_a3[c][r] = clamp_q30((int64_t)llround(a3 * one));
        }
    }

    svf_luts_ready = 1;
}

static inline int16_t at2150_process_sample(int16_t ym_sample,
                                            uint8_t mode,
                                            uint8_t cutoff,
                                            uint8_t resonance,
                                            uint8_t volume)
{
    /* Spec rev 0.2 section 5.7 (conversion d'entree documentee, validee par
     * le proprietaire) : le mix YM2149 est unipolaire (0..32767). En Q2.30,
     * x = ym_sample << 14 conserve le point de fonctionnement ~0,5 pleine
     * echelle de l'ancien x = ym_sample << 7 en Q1.23 — sans quoi le signal
     * serait a ~0,004 FS et aucune saturation (donc CLIP) ne se produirait
     * jamais. Le bypass n'est pas modifie (spec 3.3). */
    int64_t x = ((int64_t)ym_sample) << 14;

    /* Bound cutoff to valid LUT range (0..127) for safety */
    uint8_t c = cutoff & 0x7f;
    uint8_t r = resonance & 0x0f;

    int64_t a1 = svf_lut_a1[c][r];
    int64_t a2 = svf_lut_a2[c][r];
    int64_t a3 = svf_lut_a3[c][r];
    int64_t k  = svf_lut_k[r];

    int64_t ic1eq = at2150_state.ic1eq;
    int64_t ic2eq = at2150_state.ic2eq;

    /* Spec 5.6 figee : saturation apres chaque produit (dans mul_q30), puis
     * sur v1/v2/v3 et les mises a jour d'etat. */
    int64_t v3 = sat_q30(x - ic2eq);
    int64_t v1 = sat_q30(mul_q30(a1, ic1eq) + mul_q30(a2, v3));
    int64_t v2 = sat_q30(ic2eq + mul_q30(a2, ic1eq) + mul_q30(a3, v3));

    at2150_state.ic1eq = sat_q30(2 * v1 - ic1eq);
    at2150_state.ic2eq = sat_q30(2 * v2 - ic2eq);

    int64_t y;
    switch (mode) {
        case AT2150_MODE_LP:
            y = v2;
            break;
        case AT2150_MODE_BP:
            y = v1;
            break;
        case AT2150_MODE_HP:
            /* HP = x - k*v1 - v2, avec k = 1/Q non sature (k = 2,000 a
             * r=0, spec 5.3/5.6). */
            y = sat_q30(x - mul_q30(k, v1) - v2);
            break;
        default:
            y = v2;
            break;
    }

    /* Spec 4.10 : makeup gain post-filtre, gain(v) = v/64, chemin filtre
     * uniquement. En Q2.30 : gain_q30 = v << 24 (64 << 24 = 2^30 = 1,0) ;
     * v=127 -> ~x1,98, representable sans saturation (plage ±4, decision 2).
     * Troncature vers zero via mul_q30, saturation de sortie ci-dessous. */
    int64_t gain_q30 = ((int64_t)(volume & 0x7f)) << 24;
    y = mul_q30(y, gain_q30);

    /* Conversion de sortie : y >> 14 (equivalent de l'ancien >> 7 en Q1.23),
     * saturee vers int16 ; la saturation de sortie positionne CLIP (4.5). */
    int64_t out = y >> 14;
    if (out > 32767) { out = 32767; at2150_state.clip = 1; }
    if (out < -32768) { out = -32768; at2150_state.clip = 1; }
    return (int16_t)out;
}

#endif /* STONSYNTH_HAS_SDL2 */

/* Reset AT2150A state (called on hardware reset) — spec rev 0.2 section 3.2
 * (valeurs figees) : CTRL=0, CUTOFF=80, RESONANCE=0, VOLUME=64, integrateurs
 * vides, CLIP=0. */
void at2150_reset(void)
{
    at2150_state.ctrl      = 0; /* EN = 0 (bypass), MODE = 0 (LP) */
    /* cutoff=0 correspond à fc = 40 Hz (mapping fc = 40·300^(c/127)) :
     * un passe-bas y est quasi inaudible (-41 dB). Défaut audible dans
     * les 3 modes (LP -1,5 dB, BP/HP -10 dB sur une carrée 440 Hz). */
    at2150_state.cutoff    = AT2150_DEFAULT_CUTOFF;
    at2150_state.resonance = AT2150_DEFAULT_RESONANCE;
    at2150_state.volume    = AT2150_DEFAULT_VOLUME; /* 64 = gain unitaire */
    at2150_state.prev_en   = 0;
    at2150_state.clip      = 0;
    at2150_state.ic1eq     = 0;
    at2150_state.ic2eq     = 0;
}

/* ============================================================================
 * 2. Historical YM2149 PSG State & SDL2 Backend
 * ============================================================================ */

typedef struct
{
    unsigned int finetune;
    unsigned int crsetune;
    unsigned int amplitude;
} YM_Voice;

unsigned int YM_select;

struct Snd
{
    YM_Voice YM_ChannelA;
    YM_Voice YM_ChannelB;
    YM_Voice YM_ChannelC;
    unsigned int YM_NoiseControl;
    unsigned int YM_MixerControl;
    unsigned int YM_Envelope_fine_period;
    unsigned int YM_Envelope_crse_period;
    unsigned int YM_Envelope_shape;
    unsigned int IO_PortA;
    unsigned int IO_PortB;
    unsigned char YM_flag;
    unsigned char Server_Exit;
} Snd;

#ifdef STONSYNTH_HAS_SDL2

static const int16_t ym_level[32] = {
       0,   15,   22,   31,   44,   62,   88,  125,
     177,  250,  354,  500,  707, 1000, 1414, 2000,
    2828, 4000, 5657, 8000, 9000, 9500, 9800,10000,
   10100,10200,10300,10350,10400,10450,10480,10500
};

static struct {
    SDL_AudioDeviceID dev;
    int initialized;

    uint32_t tone_cnt[3];
    uint8_t  tone_out[3];

    uint32_t noise_cnt;
    uint32_t noise_lfsr;
    uint8_t  noise_out;

    uint32_t env_cnt;
    uint8_t  env_step;
    int8_t   env_dir;
    uint8_t  env_hold;
    uint8_t  env_alt;
    uint8_t  env_holding;

    double   clock_accum;
} ym_state;

static void ym_envelope_reset(void)
{
    uint8_t shape = Snd.YM_Envelope_shape & 0x0f;
    ym_state.env_cnt = 0;
    ym_state.env_step = 0;
    ym_state.env_holding = 0;

    if (shape & 0x04) {
        ym_state.env_dir = 1;
    } else {
        ym_state.env_dir = -1;
    }

    if (!(shape & 0x08)) {
        /* CONT=0 : course unique puis maintien au niveau final de la course.
         * Les bits ALT/HOLD sont ignores (spec rev 0.2 section 3.6) :
         * formes 0x0-0x3 -> maintien a 0, formes 0x4-0x7 -> maintien au
         * niveau max (31). env_alt doit donc rester a 0 (le mettre a 1 pour
         * les formes 0x4-0x7 les faisait redescendre a 0 : non-conformite
         * de la revue du 20/12/2026). */
        ym_state.env_hold = 1;
        ym_state.env_alt = 0;
    } else {
        ym_state.env_hold = (shape & 0x01) ? 1 : 0;
        ym_state.env_alt  = (shape & 0x02) ? 1 : 0;
    }
}

static inline uint8_t ym_envelope_level(void)
{
    return (ym_state.env_dir > 0) ? ym_state.env_step : (uint8_t)(31 - ym_state.env_step);
}

static void ym_step_250khz(void)
{
    uint32_t period[3];
    period[0] = ((Snd.YM_ChannelA.crsetune & 0x0f) << 8) | (Snd.YM_ChannelA.finetune & 0xff);
    period[1] = ((Snd.YM_ChannelB.crsetune & 0x0f) << 8) | (Snd.YM_ChannelB.finetune & 0xff);
    period[2] = ((Snd.YM_ChannelC.crsetune & 0x0f) << 8) | (Snd.YM_ChannelC.finetune & 0xff);

    for (int ch = 0; ch < 3; ch++) {
        uint32_t p = (period[ch] == 0) ? 1 : period[ch];
        ym_state.tone_cnt[ch]++;
        /* Spec rev 0.2 section 3.6 (manuel Yamaha YM2149) : fT = fMaster/(16*TP).
         * A 250 kHz (fMaster/8), la demi-periode fait TP pas : bascule tous
         * les TP pas, periode complete 2*TP pas -> fT = 125000/TP.
         * (L'ancienne condition >= p*2 donnait 62500/TP, un octave trop bas.) */
        if (ym_state.tone_cnt[ch] >= p) {
            ym_state.tone_cnt[ch] = 0;
            ym_state.tone_out[ch] ^= 1;
        }
    }

    uint32_t nper = Snd.YM_NoiseControl & 0x1f;
    if (nper == 0) nper = 1;
    ym_state.noise_cnt++;
    /* Spec rev 0.2 section 3.6 : fN = fMaster/(16*NP) -> avancement du LFSR
     * tous les 2*NP pas a 250 kHz. nper*2 est CORRECT, ne pas modifier. */
    if (ym_state.noise_cnt >= nper * 2) {
        ym_state.noise_cnt = 0;
        uint32_t bit = ((ym_state.noise_lfsr >> 0) ^ (ym_state.noise_lfsr >> 3)) & 1;
        ym_state.noise_lfsr = (ym_state.noise_lfsr >> 1) | (bit << 16);
        ym_state.noise_out = ym_state.noise_lfsr & 1;
    }

    uint32_t eper = ((Snd.YM_Envelope_crse_period & 0xff) << 8) | (Snd.YM_Envelope_fine_period & 0xff);
    if (eper == 0) eper = 1;
    ym_state.env_cnt++;
    /* Spec rev 0.2 section 3.6 (manuel Yamaha YM2149) : fE = fMaster/(256*EP).
     * A 250 kHz, un pas d'enveloppe tous les EP pas, 32 pas par cycle ->
     * fE = 250000/(32*EP) = fMaster/(256*EP).
     * (L'ancienne condition >= eper*2 donnait fMaster/(512*EP).) */
    if (ym_state.env_cnt >= eper) {
        ym_state.env_cnt = 0;
        if (!ym_state.env_holding) {
            ym_state.env_step++;
            if (ym_state.env_step >= 32) {
                if (ym_state.env_hold) {
                    ym_state.env_step = 31;
                    ym_state.env_holding = 1;
                    if (ym_state.env_alt) {
                        ym_state.env_dir = -ym_state.env_dir;
                    }
                } else {
                    ym_state.env_step = 0;
                    if (ym_state.env_alt) {
                        ym_state.env_dir = -ym_state.env_dir;
                    }
                }
            }
        }
    }
}

static void ym_render_samples(int16_t *out, int samples)
{
    const double steps_per_sample = YM_STEP_CLOCK / (double)AUDIO_FREQ;

    if (Snd.YM_flag) {
        ym_envelope_reset();
        Snd.YM_flag = 0;
    }

    uint8_t mixer = (uint8_t)Snd.YM_MixerControl;
    uint8_t amp[3] = {
        (uint8_t)Snd.YM_ChannelA.amplitude,
        (uint8_t)Snd.YM_ChannelB.amplitude,
        (uint8_t)Snd.YM_ChannelC.amplitude
    };

    for (int i = 0; i < samples; i++) {
        ym_state.clock_accum += steps_per_sample;
        while (ym_state.clock_accum >= 1.0) {
            ym_state.clock_accum -= 1.0;
            ym_step_250khz();
        }

        int32_t mix = 0;
        uint8_t env_lvl = ym_envelope_level();

        for (int ch = 0; ch < 3; ch++) {
            uint8_t tone_en  = (mixer >> ch) & 1;
            uint8_t noise_en = (mixer >> (ch + 3)) & 1;
            uint8_t gate = (ym_state.tone_out[ch] | tone_en) & (ym_state.noise_out | noise_en);

            if (gate) {
                uint8_t vol5;
                if (amp[ch] & 0x10) {
                    vol5 = env_lvl;
                } else {
                    vol5 = ((amp[ch] & 0x0f) << 1) | ((amp[ch] & 0x0f) ? 1 : 0);
                }
                mix += ym_level[vol5];
            }
        }

        if (mix > 32767) mix = 32767;
        int16_t ym_sample = (int16_t)mix;

        uint8_t ctrl = at2150_state.ctrl;
        uint8_t en   = ctrl & AT2150_CTRL_EN_MASK;

        if (!en) {
            /* Bypass strict : VOLUME ignoré, sortie bit-identique (spec 3.3, 4.10) */
            at2150_state.prev_en = 0;
            out[i] = ym_sample;
        } else {
            if (!at2150_state.prev_en) {
                at2150_state.ic1eq = 0;
                at2150_state.ic2eq = 0;
                at2150_state.prev_en = 1;
            }
            /* Capture atomique du triplet (CUTOFF, RESONANCE, VOLUME)
             * à la frontière d'échantillon (spec 5.8). */
            uint8_t mode   = (ctrl & AT2150_CTRL_MODE_MASK) >> AT2150_CTRL_MODE_SHIFT;
            uint8_t cutoff = at2150_state.cutoff;
            uint8_t res    = at2150_state.resonance;
            uint8_t vol    = at2150_state.volume;
            out[i] = at2150_process_sample(ym_sample, mode, cutoff, res, vol);
        }

        if (at2150_pcm_dump) {
            fwrite(&out[i], sizeof(int16_t), 1, at2150_pcm_dump);
        }
    }
}

static void ym_audio_callback(void *userdata, Uint8 *stream, int len)
{
    (void)userdata;
    int16_t *out = (int16_t *)stream;
    int samples = len / (int)sizeof(int16_t);
    ym_render_samples(out, samples);
}

static void ym_audio_shutdown(void)
{
    if (ym_state.initialized && ym_state.dev != 0) {
        SDL_CloseAudioDevice(ym_state.dev);
        ym_state.dev = 0;
        ym_state.initialized = 0;
    }
}

static void ym_audio_init_once(void)
{
    if (ym_state.initialized) return;
    ym_state.initialized = 1;
    ym_state.noise_lfsr = 1;
    Snd.YM_MixerControl = 0xff;
    at2150_reset();
    at2150_init_luts();

    if (SDL_WasInit(SDL_INIT_AUDIO) == 0) {
        if (SDL_InitSubSystem(SDL_INIT_AUDIO) < 0) {
            fprintf(stderr, "STonSynth audio: SDL_InitSubSystem failed: %s\n", SDL_GetError());
            return;
        }
    }

    SDL_AudioSpec want, have;
    SDL_zero(want);
    want.freq = AUDIO_FREQ;
    want.format = AUDIO_S16SYS;
    want.channels = 1;
    want.samples = 1024;
    want.callback = ym_audio_callback;

    ym_state.dev = SDL_OpenAudioDevice(NULL, 0, &want, &have, 0);
    if (ym_state.dev == 0) {
        fprintf(stderr, "STonSynth audio: SDL_OpenAudioDevice failed: %s\n", SDL_GetError());
        return;
    }

    atexit(ym_audio_shutdown);
    SDL_PauseAudioDevice(ym_state.dev, 0);
}

static void ym_reset_for_capture(void)
{
    for (int ch = 0; ch < 3; ch++) {
        ym_state.tone_cnt[ch] = 0;
        ym_state.tone_out[ch] = 0;
    }
    ym_state.noise_cnt   = 0;
    ym_state.noise_lfsr  = 1;
    ym_state.noise_out   = 0;
    ym_state.env_cnt     = 0;
    ym_state.env_step    = 0;
    ym_state.env_dir     = -1;
    ym_state.env_hold    = 0;
    ym_state.env_alt     = 0;
    ym_state.env_holding = 0;
    ym_state.clock_accum = 0.0;

    Snd.YM_ChannelA.finetune = 0;
    Snd.YM_ChannelA.crsetune = 0;
    Snd.YM_ChannelA.amplitude = 0;
    Snd.YM_ChannelB.finetune = 0;
    Snd.YM_ChannelB.crsetune = 0;
    Snd.YM_ChannelB.amplitude = 0;
    Snd.YM_ChannelC.finetune = 0;
    Snd.YM_ChannelC.crsetune = 0;
    Snd.YM_ChannelC.amplitude = 0;
    Snd.YM_NoiseControl = 0;
    Snd.YM_MixerControl = 0xff;
    Snd.YM_Envelope_fine_period = 0;
    Snd.YM_Envelope_crse_period = 0;
    Snd.YM_Envelope_shape = 0;
    Snd.YM_flag = 0;
    YM_select = 0;
}

#endif /* STONSYNTH_HAS_SDL2 */

/* ============================================================================
 * 3. AT2150A Independent MMIO Register Interface (16-bit aligned, big-endian)
 * ============================================================================ */

uint16_t at2150_read_w(uint32_t offset)
{
    /* Cookie matériel AT25 (spec rev 0.2 section 4.9, figé) : registre
     * COOKIE en lecture seule, 4 octets à base+$10..$13, ASCII "AT25".
     * Le « 0 si absent » est garanti par le câblage de la fenêtre MMIO
     * (at2150_mmio_read, spec 4.1), pas ici. */
    if (offset >= AT2150_REG_COOKIE && offset < AT2150_REG_COOKIE + 4)
        return (uint16_t)(uint8_t)AT2150_COOKIE_STR[offset - AT2150_REG_COOKIE];

    switch (offset) {
        case AT2150_REG_ID:        return (uint16_t)AT2150_ID_VALUE;
        case AT2150_REG_REV:       return (uint16_t)AT2150_REV_VALUE;
        case AT2150_REG_CTRL:      return (uint16_t)(at2150_state.ctrl & 0x07);
        case AT2150_REG_CUTOFF:    return (uint16_t)at2150_state.cutoff;
        case AT2150_REG_RESONANCE: return (uint16_t)(at2150_state.resonance & 0x0f);
        case AT2150_REG_STATUS: {
            /* Spec rev 0.2 section 4.5 (fige) : bit0 = EN (miroir CTRL.EN),
             * bit1 = CLIP sticky (auto-efface par CETTE lecture), bits 7-2 = 0. */
            uint16_t s = (uint16_t)((at2150_state.ctrl & AT2150_CTRL_EN_MASK)
                                    | (at2150_state.clip ? AT2150_STATUS_CLIP_MASK : 0));
            at2150_state.clip = 0;
            return s;
        }
        case AT2150_REG_VOLUME:    return (uint16_t)at2150_state.volume;
        default:                   return 0x0000;
    }
}

void at2150_write_w(uint32_t offset, uint16_t val)
{
    uint8_t low = (uint8_t)(val & 0xff);

#ifdef STONSYNTH_HAS_SDL2
    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_LockAudioDevice(ym_state.dev);
    }
#endif

    switch (offset) {
        case AT2150_REG_CTRL:
            at2150_state.ctrl = low & 0x07;
            break;
        case AT2150_REG_CUTOFF:
            /* Spec 5.2: 0..127 accepted; 128..255 ignored (no wrap, no clamp) */
            if (low <= AT2150_CUTOFF_MAX)
                at2150_state.cutoff = low;
            break;
        case AT2150_REG_RESONANCE:
            at2150_state.resonance = low & 0x0f;
            break;
        case AT2150_REG_VOLUME:
            /* Spec 4.10: 0..127 accepted; 128..255 ignored (registre inchangé) */
            if (low <= AT2150_VOLUME_MAX)
                at2150_state.volume = low;
            break;
        case AT2150_REG_ID:
        case AT2150_REG_REV:
        case AT2150_REG_STATUS:
        default:
            break;
    }

#ifdef STONSYNTH_HAS_SDL2
    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
    }
#endif
}

/* ============================================================================
 * 4. Historical YM2149 Hardware Register emulation ($FF8800-$FF8803)
 * ============================================================================ */

/* ---------------------------------------------------------------------------
 * AT2150A spec rev 0.2, section 3.1 (decision 1, figee) : les ports YM
 * historiques $FF8800/$FF8802 ne donnent acces a AUCUN registre AT2150.
 * Le selecteur est decode sur 4 bits comme sur un YM2149 historique, TOUJOURS
 * (meme si at2150_present = 1, meme en bypass) : les valeurs 16..23 aliasent
 * les registres YM 0..7. L'acces a l'extension se fait exclusivement via la
 * fenetre MMIO independante $FF8900 (at2150_read_w/at2150_write_w, cablee dans
 * stonxcpu/iotab.c) et la detection par le cookie matériel AT25 (spec 4.9).
 * ------------------------------------------------------------------------- */

B LOAD_B_ff8800(void)
{
    switch (YM_select & 15)
    {
        case 0:  return Snd.YM_ChannelA.finetune;
        case 1:  return Snd.YM_ChannelA.crsetune;
        case 2:  return Snd.YM_ChannelB.finetune;
        case 3:  return Snd.YM_ChannelB.crsetune;
        case 4:  return Snd.YM_ChannelC.finetune;
        case 5:  return Snd.YM_ChannelC.crsetune;
        case 6:  return Snd.YM_NoiseControl;
        case 7:  return Snd.YM_MixerControl;
        case 8:  return Snd.YM_ChannelA.amplitude;
        case 9:  return Snd.YM_ChannelB.amplitude;
        case 10: return Snd.YM_ChannelC.amplitude;
        case 11: return Snd.YM_Envelope_fine_period;
        case 12: return Snd.YM_Envelope_crse_period;
        case 13: return Snd.YM_Envelope_shape;
        case 14: return snd_porta & 0xf8;
        case 15: return Snd.IO_PortB;
    }
    return 0;
}

B LOAD_B_ff8801(void) { return (B) 0xff; }
B LOAD_B_ff8802(void) { return (B) 0; }
B LOAD_B_ff8803(void) { return (B) 0xff; }

void STORE_B_ff8800(B v) { YM_select = v; } /* raw value; YM2149 decodes 4 bits on use */
void STORE_B_ff8801(B v) { UNUSED(v); }

/* ---------------------------------------------------------------------------
 * Test harness: trace of every write to the PSG ports ($FF8800/$FF8802).
 *
 * If the environment variable STONSYNTH_YM_TRACE names a file, each data
 * write ($FF8802) appends one line "W <select> <value>" to it (select is
 * the raw $FF8800 value; YM2149 registers are 0..15, values 16..23 wrap to
 * 0..7 like on a historical YM2149 — spec rev 0.2 section 3.1: no AT2150
 * register is reachable from these ports). The file is fflush()ed after
 * each line so a test can read it while the emulator keeps running. This
 * gives automated tests a complete, ordered record of the register writes
 * made by the emulated 68000 program, without the interactive console.
 * ------------------------------------------------------------------------- */
static FILE *ym_trace_file(void)
{
    static FILE *f = NULL;
    static int tried = 0;
    if (!tried) {
        const char *path;
        tried = 1;
        path = getenv("STONSYNTH_YM_TRACE");
        if (path != NULL && path[0] != '\0')
            f = fopen(path, "w");
    }
    return f;
}

static void ym_trace_write(unsigned int sel, unsigned int val)
{
    FILE *f = ym_trace_file();
    if (f != NULL) {
        fprintf(f, "W %u %u\n", sel, val);
        fflush(f);
    }
}

static void ym_write_reg_unlocked(uint8_t reg, uint8_t val)
{
    YM_select = reg & 15;
    switch (YM_select)
    {
        case 0:  Snd.YM_ChannelA.finetune = val & 0xff; break;
        case 1:  Snd.YM_ChannelA.crsetune = val & 0x0f; break;
        case 2:  Snd.YM_ChannelB.finetune = val & 0xff; break;
        case 3:  Snd.YM_ChannelB.crsetune = val & 0x0f; break;
        case 4:  Snd.YM_ChannelC.finetune = val & 0xff; break;
        case 5:  Snd.YM_ChannelC.crsetune = val & 0x0f; break;
        case 6:  Snd.YM_NoiseControl = val & 0x1f; break;
        case 7:  Snd.YM_MixerControl = val & 0xff; break;
        case 8:  Snd.YM_ChannelA.amplitude = val & 0x1f; break;
        case 9:  Snd.YM_ChannelB.amplitude = val & 0x1f; break;
        case 10: Snd.YM_ChannelC.amplitude = val & 0x1f; break;
        case 11: Snd.YM_Envelope_fine_period = val & 0xff; break;
        case 12: Snd.YM_Envelope_crse_period = val & 0xff; break;
        case 13:
            Snd.YM_Envelope_shape = val & 0x0f;
            Snd.YM_flag = 1;
#ifdef STONSYNTH_HAS_SDL2
            ym_envelope_reset();
            Snd.YM_flag = 0;
#endif
            break;
        case 14: snd_porta = val; break;
        case 15: Snd.IO_PortB = val; write_parallel(val); break;
    }
}

void STORE_B_ff8802(B v)
{
#ifdef STONSYNTH_HAS_SDL2
    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_LockAudioDevice(ym_state.dev);
    }
#endif

    ym_trace_write((unsigned int)YM_select, (unsigned int)(uint8_t)v);

    /* Spec rev 0.2 section 3.1: selectors always wrap to 4 bits like a
     * historical YM2149 — no AT2150 register is reachable here, whatever
     * at2150_present is. AT2150 registers are accessed only through the
     * independent MMIO window ($FF8900) via at2150_read_w/at2150_write_w.
     *
     * Double-lock fix (spec 6.2): at2150_write_w() is no longer called
     * under this lock — it takes the SDL audio lock itself, so each MMIO
     * transaction holds the lock exactly once. */
    ym_write_reg_unlocked((uint8_t)(YM_select & 15), (uint8_t)v);

#ifdef STONSYNTH_HAS_SDL2
    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
    }
#endif
}

void STORE_B_ff8803(B v) { UNUSED(v); }

/* ============================================================================
 * 4 bis. Fenêtre MMIO indépendante AT2150A $FF8900-$FF8913 (spec rev 0.2,
 * sections 4.1/4.2/4.9, valeurs figées) : accès 68000 par MOVE.B, registres
 * aux offsets pairs, cookie AT25 en 4 octets à +$10..+$13.
 *
 * Comportement sans AT2150 présent (spec 4.1, figé) : lectures -> 0, JAMAIS
 * de bus error ; écritures ignorées. Le gating est fait ici (câblage machine) :
 * at2150_read_w/at2150_write_w restent l'interface hôte du chip.
 * ========================================================================== */

static B at2150_mmio_read(unsigned int off)
{
    if (!at2150_present)
        return 0;                       /* spec 4.1 : retour 0, pas de bus error */
    if (off >= 0x10 && off <= 0x13)
        return (B)(at2150_read_w(AT2150_REG_COOKIE + (off - 0x10)) & 0xff);
    if (off & 1)
        return 0;                       /* offsets impairs : lecture 0 (4.2) */
    return (B)(at2150_read_w(off) & 0xff);
}

static void at2150_mmio_write(unsigned int off, B v)
{
    if (!at2150_present)
        return;                         /* spec 4.1 : écritures ignorées */
    if (off >= 0x10 && off <= 0x13)
        return;                         /* COOKIE en lecture seule (4.9) */
    if (off & 1)
        return;                         /* offsets impairs : ignorés (4.2) */
    /* Trace de test : « M <offset> <valeur> » dans le même fichier que la
     * trace YM (STONSYNTH_YM_TRACE), pour les tests automatisés. */
    {
        FILE *f = ym_trace_file();
        if (f != NULL) {
            fprintf(f, "M %u %u\n", off, (unsigned int)(uint8_t)v);
            fflush(f);
        }
    }
    /* Un seul verrou par transaction : at2150_write_w prend le verrou SDL
     * lui-même (spec 6.2, correctif C1 du double verrouillage). */
    at2150_write_w(off, (uint16_t)(uint8_t)v);
}

#define AT2150_MMIO_BYTE(h, l)                                                \
    B LOAD_B_ff89##h##l(void) { return at2150_mmio_read(0x##h##l); }         \
    void STORE_B_ff89##h##l(B v) { at2150_mmio_write(0x##h##l, v); }

AT2150_MMIO_BYTE(0, 0)
AT2150_MMIO_BYTE(0, 1)
AT2150_MMIO_BYTE(0, 2)
AT2150_MMIO_BYTE(0, 3)
AT2150_MMIO_BYTE(0, 4)
AT2150_MMIO_BYTE(0, 5)
AT2150_MMIO_BYTE(0, 6)
AT2150_MMIO_BYTE(0, 7)
AT2150_MMIO_BYTE(0, 8)
AT2150_MMIO_BYTE(0, 9)
AT2150_MMIO_BYTE(0, a)
AT2150_MMIO_BYTE(0, b)
AT2150_MMIO_BYTE(0, c)
AT2150_MMIO_BYTE(0, d)
AT2150_MMIO_BYTE(0, e)
AT2150_MMIO_BYTE(0, f)
AT2150_MMIO_BYTE(1, 0)
AT2150_MMIO_BYTE(1, 1)
AT2150_MMIO_BYTE(1, 2)
AT2150_MMIO_BYTE(1, 3)

/* ============================================================================
 * 5. Builtin test routines & deterministic PCM capture
 * ============================================================================ */

static void ym_write_reg(uint8_t reg, uint8_t val)
{
    STORE_B_ff8800((B)reg);
    STORE_B_ff8802((B)val);
}

/* Dump des registres YM2149 ombrés pour les tests (commande shell ymdump).
 * Une ligne unique, facile à parser : périodes 12 bits recombinées,
 * volumes 5 bits, mixeur et bruit. */
void ym_dump_state(void)
{
    unsigned int perA = ((Snd.YM_ChannelA.crsetune & 0x0f) << 8) | (Snd.YM_ChannelA.finetune & 0xff);
    unsigned int perB = ((Snd.YM_ChannelB.crsetune & 0x0f) << 8) | (Snd.YM_ChannelB.finetune & 0xff);
    unsigned int perC = ((Snd.YM_ChannelC.crsetune & 0x0f) << 8) | (Snd.YM_ChannelC.finetune & 0xff);
    ec_stderr("YMDUMP A per=%u vol=%u B per=%u vol=%u C per=%u vol=%u mixer=%02X noise=%02X\n",
              perA, Snd.YM_ChannelA.amplitude & 0x1f,
              perB, Snd.YM_ChannelB.amplitude & 0x1f,
              perC, Snd.YM_ChannelC.amplitude & 0x1f,
              Snd.YM_MixerControl & 0xff, Snd.YM_NoiseControl & 0x1f);
}

void ym_audio_test(void)
{
#ifdef STONSYNTH_HAS_SDL2
    static const uint16_t notes[4] = { 478, 379, 319, 239 };

    ym_audio_init_once();

    ym_write_reg(7, 0xFE);
    ym_write_reg(8, 0x10);
    ym_write_reg(11, 0x00);
    ym_write_reg(12, 0x07);

    for (int i = 0; i < 4; i++) {
        uint16_t p = notes[i];
        ym_write_reg(0, (uint8_t)(p & 0xFF));
        ym_write_reg(1, (uint8_t)((p >> 8) & 0x0F));
        ym_write_reg(13, 0x09);
        SDL_Delay(220);
    }

    SDL_Delay(250);
    ym_write_reg(8, 0x00);
    ym_write_reg(7, 0xFF);
#else
    fprintf(stderr, "STonSynth: audio disabled (rebuild with -DSTONSYNTH_ENABLE_AUDIO=ON)\n");
#endif
}

/* ----------------------------------------------------------------------------
 * Baseline YM2149 normative (spec rev 0.2 section 3.6) : test deterministe
 * des divideurs tone/bruit/enveloppe et balayage des 16 formes d'enveloppe.
 *
 * N'ouvre PAS le device audio SDL et n'appelle pas ym_audio_init_once() :
 * le pas d'horloge 250 kHz est avance a la main, sans callback concurrent.
 * Commande shell : « ymbaseline ». Lignes produit : « YMBASELINE PASS|FAIL
 * <nom> [detail] » puis « YMBASELINE DONE <ok>/<total> ».
 * ------------------------------------------------------------------------- */

#ifdef STONSYNTH_HAS_SDL2

/* Modele de reference INDEPENDANT de l'implementation : niveau d'enveloppe
 * attendu apres n pas d'enveloppe (n = 0 : etat initial), derive des formes
 * fermées de la table normative spec rev 0.2 section 3.6. */
static int ym_ref_env_level(int shape, int n)
{
    switch (shape) {
    case 0x0: case 0x1: case 0x2: case 0x3: case 0x9: /* descente, tenue a 0 */
        return n <= 31 ? 31 - n : 0;
    case 0x4: case 0x5: case 0x6: case 0x7: case 0xD: /* montee, tenue a 31 */
        return n <= 31 ? n : 31;
    case 0x8:                                         /* descentes repetees */
        return 31 - (n % 32);
    case 0xA: {                                       /* triangle descendant */
        int ph = n % 64;
        return ph <= 31 ? 31 - ph : ph - 32;
    }
    case 0xB:                                         /* descente puis tenue a 31 */
        return n <= 31 ? 31 - n : 31;
    case 0xC:                                         /* montees repetees */
        return n % 32;
    case 0xE: {                                       /* triangle montant */
        int ph = n % 64;
        return ph <= 31 ? ph : 63 - ph;
    }
    case 0xF:                                         /* montee puis tenue a 0 */
        return n <= 31 ? n : 0;
    }
    return -1;
}

static void ym_baseline_reset_clock_state(void)
{
    for (int ch = 0; ch < 3; ch++) {
        ym_state.tone_cnt[ch] = 0;
        ym_state.tone_out[ch] = 0;
    }
    ym_state.noise_cnt  = 0;
    ym_state.noise_lfsr = 1;
    ym_state.noise_out  = 0;
    ym_state.env_cnt    = 0;
    ym_state.clock_accum = 0.0;
    Snd.YM_ChannelA.finetune = 0xff; Snd.YM_ChannelA.crsetune = 0x0f;
    Snd.YM_ChannelB.finetune = 0xff; Snd.YM_ChannelB.crsetune = 0x0f;
    Snd.YM_ChannelC.finetune = 0xff; Snd.YM_ChannelC.crsetune = 0x0f;
    Snd.YM_NoiseControl = 0;
    Snd.YM_Envelope_fine_period = 1;
    Snd.YM_Envelope_crse_period = 0;
    Snd.YM_Envelope_shape = 0;
}

#endif /* STONSYNTH_HAS_SDL2 */

void ym_baseline_test(void)
{
#ifdef STONSYNTH_HAS_SDL2
    int pass = 0, total = 0;

#define YM_CHECK(name, cond, fmt, ...) do {                                 \
        total++;                                                            \
        if (cond) { pass++; ec_stderr("YMBASELINE PASS %s\n", name); }      \
        else { ec_stderr("YMBASELINE FAIL %s " fmt "\n", name, __VA_ARGS__); } \
    } while (0)

    /* --- Divideur tone : fT = fMaster/(16*TP) = 125000/TP a 250 kHz --- */
    ym_baseline_reset_clock_state();
    Snd.YM_ChannelA.finetune = 0xDE;  /* TP = 478 */
    Snd.YM_ChannelA.crsetune = 0x01;
    {
        int toggle_step[8] = {0}, ntoggle = 0, prev = 0;
        for (int k = 1; k <= 2000; k++) {
            ym_step_250khz();
            if (ym_state.tone_out[0] != prev) {
                prev = ym_state.tone_out[0];
                if (ntoggle < 8) toggle_step[ntoggle] = k;
                ntoggle++;
            }
        }
        /* Bascules attendues aux pas 478, 956, 1434, 1912 (demi-periode =
         * TP pas) -> fT = 250000/956 = 261,5 Hz pour TP=478. */
        YM_CHECK("tone TP=478 bascules aux pas 478/956/1434/1912",
                 ntoggle == 4 && toggle_step[0] == 478 && toggle_step[1] == 956
                 && toggle_step[2] == 1434 && toggle_step[3] == 1912,
                 "(ntoggle=%d premiers pas=%d,%d,%d,%d)",
                 ntoggle, toggle_step[0], toggle_step[1], toggle_step[2], toggle_step[3]);
    }

    /* TP = 0 traite comme TP = 1 : bascule a chaque pas. */
    ym_baseline_reset_clock_state();
    Snd.YM_ChannelA.finetune = 0;
    Snd.YM_ChannelA.crsetune = 0;
    {
        int ntoggle = 0, prev = 0;
        for (int k = 1; k <= 10; k++) {
            ym_step_250khz();
            if (ym_state.tone_out[0] != prev) { prev = ym_state.tone_out[0]; ntoggle++; }
        }
        YM_CHECK("tone TP=0 -> TP=1 (bascule a chaque pas)", ntoggle == 10,
                 "(ntoggle=%d)", ntoggle);
    }

    /* --- Divideur bruit : fN = fMaster/(16*NP), LFSR tous les 2*NP pas --- */
    ym_baseline_reset_clock_state();
    Snd.YM_NoiseControl = 3;  /* NP = 3 -> avancement tous les 6 pas */
    {
        int nadv = 0, first = 0;
        for (int k = 1; k <= 60; k++) {
            ym_step_250khz();
            if (ym_state.noise_cnt == 0) { if (!first) first = k; nadv++; }
        }
        YM_CHECK("bruit NP=3 avance tous les 6 pas (10 avances en 60 pas)",
                 nadv == 10 && first == 6, "(nadv=%d first=%d)", nadv, first);
    }

    /* --- Divideur enveloppe : fE = fMaster/(256*EP) --- */
    ym_baseline_reset_clock_state();
    Snd.YM_Envelope_fine_period = 100;  /* EP = 100 */
    Snd.YM_Envelope_shape = 0x8;        /* CONT=1 sans HOLD : pas continus */
    ym_envelope_reset();
    {
        for (int k = 1; k <= 100; k++) ym_step_250khz();
        int step_at_100 = ym_state.env_step;
        for (int k = 101; k <= 350; k++) ym_step_250khz();
        YM_CHECK("enveloppe EP=100 : 1 pas tous les 100 pas d'horloge",
                 step_at_100 == 1 && ym_state.env_step == 3,
                 "(env_step a 100=%d, a 350=%d)", step_at_100, ym_state.env_step);
    }

    /* Cycle complet = 32 pas d'enveloppe : EP=1 -> boucle au pas 32. */
    ym_baseline_reset_clock_state();
    Snd.YM_Envelope_shape = 0x8;
    ym_envelope_reset();
    {
        for (int k = 1; k <= 32; k++) ym_step_250khz();
        YM_CHECK("enveloppe EP=1 : cycle de 32 pas (fE = fMaster/256)",
                 ym_state.env_step == 0 && ym_state.env_cnt == 0,
                 "(env_step=%d env_cnt=%d)", ym_state.env_step, ym_state.env_cnt);
    }

    /* --- Balayage des 16 formes d'enveloppe (EP=1, 200 pas compares) --- */
    for (int shape = 0; shape < 16; shape++) {
        char name[64];
        int mismatches = 0, first_bad = -1;
        ym_baseline_reset_clock_state();
        Snd.YM_Envelope_shape = shape;
        ym_envelope_reset();
        if (ym_envelope_level() != ym_ref_env_level(shape, 0)) {
            mismatches++; first_bad = 0;
        }
        for (int k = 1; k <= 200; k++) {
            ym_step_250khz();
            int got = ym_envelope_level();
            int want = ym_ref_env_level(shape, k);
            if (got != want) {
                if (mismatches == 0) first_bad = k;
                mismatches++;
            }
        }
        snprintf(name, sizeof(name), "enveloppe forme 0x%X", shape);
        YM_CHECK(name, mismatches == 0,
                 "(%d divergences, premiere au pas %d)", mismatches, first_bad);
    }

    ec_stderr("YMBASELINE DONE %d/%d\n", pass, total);
#undef YM_CHECK
#else
    fprintf(stderr, "STonSynth: audio disabled (rebuild with -DSTONSYNTH_ENABLE_AUDIO=ON)\n");
#endif
}

void at2150_audio_test(void)
{
#ifdef STONSYNTH_HAS_SDL2
    ym_audio_init_once();

    ym_write_reg(0, 568 & 0xFF);
    ym_write_reg(1, (568 >> 8) & 0x0F);
    ym_write_reg(7, 0xFE);
    ym_write_reg(8, 0x0F);

    at2150_write_w(AT2150_REG_RESONANCE, 12);
    at2150_write_w(AT2150_REG_CTRL, AT2150_CTRL_EN_MASK | (AT2150_MODE_LP << AT2150_CTRL_MODE_SHIFT));

    for (int c = 20; c <= 240; c += 4) {
        at2150_write_w(AT2150_REG_CUTOFF, (uint16_t)c);
        SDL_Delay(15);
    }
    for (int c = 240; c >= 20; c -= 4) {
        at2150_write_w(AT2150_REG_CUTOFF, (uint16_t)c);
        SDL_Delay(15);
    }

    at2150_write_w(AT2150_REG_CTRL, 0x00);
    ym_write_reg(8, 0x00);
    ym_write_reg(7, 0xFF);
#else
    fprintf(stderr, "STonSynth: audio disabled (rebuild with -DSTONSYNTH_ENABLE_AUDIO=ON)\n");
#endif
}

int at2150_capture_mode_raw(const char *path,
                             uint8_t mode,
                             uint8_t cutoff,
                             uint8_t resonance,
                             uint8_t volume)
{
#ifdef STONSYNTH_HAS_SDL2
    static const uint16_t notes[4] = { 478, 379, 319, 239 };
    int16_t buf[1024];
    FILE *f;

    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_PauseAudioDevice(ym_state.dev, 1);
        SDL_LockAudioDevice(ym_state.dev);
    }

    ym_reset_for_capture();
    at2150_reset();

    at2150_state.resonance = (uint8_t)(resonance & 0x0fu);
    at2150_state.cutoff    = (uint8_t)(cutoff & 0x7fu);
    at2150_state.volume    = (uint8_t)(volume & 0x7fu);
    at2150_state.ctrl      = (uint8_t)(AT2150_CTRL_EN_MASK |
                                       ((mode & 0x03u) << AT2150_CTRL_MODE_SHIFT));

    f = fopen(path, "wb");
    if (!f) {
        if (ym_state.dev != 0) {
            SDL_UnlockAudioDevice(ym_state.dev);
            SDL_PauseAudioDevice(ym_state.dev, 0);
        }
        return -1;
    }

    ym_write_reg_unlocked(7, 0xFE);
    ym_write_reg_unlocked(8, 0x10);
    ym_write_reg_unlocked(11, 0x00);
    ym_write_reg_unlocked(12, 0x07);

    const int note_samples = (AUDIO_FREQ * 220) / 1000;
    for (int i = 0; i < 4; i++) {
        uint16_t p = notes[i];
        ym_write_reg_unlocked(0, (uint8_t)(p & 0xFF));
        ym_write_reg_unlocked(1, (uint8_t)((p >> 8) & 0x0F));
        ym_write_reg_unlocked(13, 0x09);

        int rem = note_samples;
        while (rem > 0) {
            int chunk = rem > 1024 ? 1024 : rem;
            ym_render_samples(buf, chunk);
            fwrite(buf, sizeof(int16_t), (size_t)chunk, f);
            rem -= chunk;
        }
    }

    int tail = (AUDIO_FREQ * 250) / 1000;
    ym_write_reg_unlocked(8, 0x00);
    ym_write_reg_unlocked(7, 0xFF);
    while (tail > 0) {
        int chunk = tail > 1024 ? 1024 : tail;
        ym_render_samples(buf, chunk);
        fwrite(buf, sizeof(int16_t), (size_t)chunk, f);
        tail -= chunk;
    }

    fclose(f);

    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
        SDL_PauseAudioDevice(ym_state.dev, 0);
    }
    return 0;
#else
    (void)path;
    (void)mode;
    (void)cutoff;
    (void)resonance;
    (void)volume;
    return -1;
#endif
}


/* ----------------------------------------------------------------------------
 * Captures de référence PCM (spec rev 0.2 section 7.3, chantier C5) :
 * formes d'enveloppe paramétrable et bascule de MODE sans reset d'intégrateurs.
 * ------------------------------------------------------------------------- */

#ifdef STONSYNTH_HAS_SDL2

/* Rend le programme de notes standard dans f (identique à
 * at2150_capture_mode_raw : 4 notes 478/379/319/239 de 220 ms + queue de
 * 250 ms, EP = 0x0700, volume enveloppe). shape = forme d'enveloppe écrite
 * dans le registre 13 à chaque note. Si switch_at >= 0, le MODE bascule
 * LP -> HP à l'échantillon switch_at SANS toucher EN ni les intégrateurs
 * (transition de MODE, spec rev 0.2 section 4.4). Si en_off_at/en_on_at
 * >= 0, EN est coupé à l'échantillon en_off_at (bypass strict) puis réarmé
 * à en_on_at — la boucle de rendu réinitialise alors les intégrateurs
 * (transition EN 0->1, spec rev 0.2 section 3.4). L'état du filtre est
 * porté par at2150_state.ctrl, positionné par l'appelant. */
static int render_std_program(FILE *f, uint8_t shape, long switch_at,
                              long en_off_at, long en_on_at)
{
    static const uint16_t notes[4] = { 478, 379, 319, 239 };
    int16_t buf[1024];
    long pos = 0;
    const int note_samples = (AUDIO_FREQ * 220) / 1000;
    const int tail_samples = (AUDIO_FREQ * 250) / 1000;

    ym_write_reg_unlocked(7, 0xFE);
    ym_write_reg_unlocked(8, 0x10);
    ym_write_reg_unlocked(11, 0x00);
    ym_write_reg_unlocked(12, 0x07);

    for (int i = 0; i < 4; i++) {
        uint16_t p = notes[i];
        ym_write_reg_unlocked(0, (uint8_t)(p & 0xFF));
        ym_write_reg_unlocked(1, (uint8_t)((p >> 8) & 0x0F));
        ym_write_reg_unlocked(13, shape);

        int rem = note_samples;
        while (rem > 0) {
            if (switch_at >= 0 && pos == switch_at) {
                /* Bascule de MODE : read-modify-write de CTRL préservant EN,
                 * aucun reset des intégrateurs (spec 4.4). */
                at2150_state.ctrl = (uint8_t)((at2150_state.ctrl & ~AT2150_CTRL_MODE_MASK)
                                              | (AT2150_MODE_HP << AT2150_CTRL_MODE_SHIFT));
                switch_at = -1;
            }
            if (en_off_at >= 0 && pos == en_off_at) {
                /* EN 1->0 : bypass strict à partir de cet échantillon. */
                at2150_state.ctrl = (uint8_t)(at2150_state.ctrl & ~AT2150_CTRL_EN_MASK);
                en_off_at = -1;
            }
            if (en_on_at >= 0 && pos == en_on_at) {
                /* EN 0->1 : ym_render_samples réinitialise les intégrateurs
                 * au premier échantillon filtré (spec 3.4). */
                at2150_state.ctrl = (uint8_t)(at2150_state.ctrl | AT2150_CTRL_EN_MASK);
                en_on_at = -1;
            }
            int chunk = rem > 1024 ? 1024 : rem;
            /* ne pas depasser le prochain evenement planifie */
            long next = -1;
            if (switch_at > pos) next = switch_at;
            if (en_off_at > pos && (next < 0 || en_off_at < next)) next = en_off_at;
            if (en_on_at > pos && (next < 0 || en_on_at < next)) next = en_on_at;
            if (next > pos && pos + chunk > next)
                chunk = (int)(next - pos);
            ym_render_samples(buf, chunk);
            fwrite(buf, sizeof(int16_t), (size_t)chunk, f);
            pos += chunk;
            rem -= chunk;
        }
    }

    ym_write_reg_unlocked(8, 0x00);
    ym_write_reg_unlocked(7, 0xFF);
    int rem = tail_samples;
    while (rem > 0) {
        if (en_off_at >= 0 && pos == en_off_at) {
            at2150_state.ctrl = (uint8_t)(at2150_state.ctrl & ~AT2150_CTRL_EN_MASK);
            en_off_at = -1;
        }
        if (en_on_at >= 0 && pos == en_on_at) {
            at2150_state.ctrl = (uint8_t)(at2150_state.ctrl | AT2150_CTRL_EN_MASK);
            en_on_at = -1;
        }
        int chunk = rem > 1024 ? 1024 : rem;
        long next = -1;
        if (en_off_at > pos) next = en_off_at;
        if (en_on_at > pos && (next < 0 || en_on_at < next)) next = en_on_at;
        if (next > pos && pos + chunk > next)
            chunk = (int)(next - pos);
        ym_render_samples(buf, chunk);
        fwrite(buf, sizeof(int16_t), (size_t)chunk, f);
        pos += chunk;
        rem -= chunk;
    }
    return 0;
}

#endif /* STONSYNTH_HAS_SDL2 */

/* Capture bypass du programme standard avec une forme d'enveloppe donnée
 * (vecteur de référence des 16 formes, spec 7.3). */
int at2150_capture_shape_raw(const char *path, uint8_t shape)
{
#ifdef STONSYNTH_HAS_SDL2
    FILE *f;
    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_PauseAudioDevice(ym_state.dev, 1);
        SDL_LockAudioDevice(ym_state.dev);
    }
    ym_reset_for_capture();
    at2150_reset(); /* CTRL.EN = 0 -> bypass strict (spec 3.3) */

    f = fopen(path, "wb");
    if (!f) {
        if (ym_state.dev != 0) {
            SDL_UnlockAudioDevice(ym_state.dev);
            SDL_PauseAudioDevice(ym_state.dev, 0);
        }
        return -1;
    }
    render_std_program(f, shape & 0x0f, -1, -1, -1);
    fclose(f);

    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
        SDL_PauseAudioDevice(ym_state.dev, 0);
    }
    return 0;
#else
    (void)path; (void)shape;
    return -1;
#endif
}

/* Capture filtrée (LP puis bascule vers HP à l'échantillon switch_at, sans
 * reset d'intégrateurs) du programme standard — vecteur de référence des
 * transitions de MODE (spec 7.3). */
int at2150_capture_modeswitch_raw(const char *path, uint8_t cutoff,
                                  uint8_t resonance, uint8_t volume,
                                  long switch_at)
{
#ifdef STONSYNTH_HAS_SDL2
    FILE *f;
    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_PauseAudioDevice(ym_state.dev, 1);
        SDL_LockAudioDevice(ym_state.dev);
    }
    ym_reset_for_capture();
    at2150_reset();

    at2150_state.resonance = (uint8_t)(resonance & 0x0fu);
    at2150_state.cutoff    = (uint8_t)(cutoff & 0x7fu);
    at2150_state.volume    = (uint8_t)(volume & 0x7fu);
    at2150_state.ctrl      = (uint8_t)(AT2150_CTRL_EN_MASK |
                                       (AT2150_MODE_LP << AT2150_CTRL_MODE_SHIFT));

    f = fopen(path, "wb");
    if (!f) {
        if (ym_state.dev != 0) {
            SDL_UnlockAudioDevice(ym_state.dev);
            SDL_PauseAudioDevice(ym_state.dev, 0);
        }
        return -1;
    }
    render_std_program(f, 0x09, switch_at, -1, -1);
    fclose(f);

    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
        SDL_PauseAudioDevice(ym_state.dev, 0);
    }
    return 0;
#else
    (void)path; (void)cutoff; (void)resonance; (void)volume; (void)switch_at;
    return -1;
#endif
}

/* Capture filtrée (LP) du programme standard avec transition EN 0->1 :
 * EN est coupé à l'échantillon off_at (bypass strict sur [off_at, on_at))
 * puis réarmé à on_at — ym_render_samples réinitialise alors les
 * intégrateurs (spec rev 0.2 section 3.4). Sert au test automatisé de la
 * passe M1/M2-bis (tools/test_at2150_regs.py). */
int at2150_capture_enswitch_raw(const char *path, uint8_t cutoff,
                                uint8_t resonance, uint8_t volume,
                                long off_at, long on_at)
{
#ifdef STONSYNTH_HAS_SDL2
    FILE *f;
    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_PauseAudioDevice(ym_state.dev, 1);
        SDL_LockAudioDevice(ym_state.dev);
    }
    ym_reset_for_capture();
    at2150_reset();

    at2150_state.resonance = (uint8_t)(resonance & 0x0fu);
    at2150_state.cutoff    = (uint8_t)(cutoff & 0x7fu);
    at2150_state.volume    = (uint8_t)(volume & 0x7fu);
    at2150_state.ctrl      = (uint8_t)(AT2150_CTRL_EN_MASK |
                                       (AT2150_MODE_LP << AT2150_CTRL_MODE_SHIFT));

    f = fopen(path, "wb");
    if (!f) {
        if (ym_state.dev != 0) {
            SDL_UnlockAudioDevice(ym_state.dev);
            SDL_PauseAudioDevice(ym_state.dev, 0);
        }
        return -1;
    }
    render_std_program(f, 0x09, -1, off_at, on_at);
    fclose(f);

    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
        SDL_PauseAudioDevice(ym_state.dev, 0);
    }
    return 0;
#else
    (void)path; (void)cutoff; (void)resonance; (void)volume;
    (void)off_at; (void)on_at;
    return -1;
#endif
}

int at2150_capture_ymtest_raw(const char *path, int enable_filter)
{
#ifdef STONSYNTH_HAS_SDL2
    static const uint16_t notes[4] = { 478, 379, 319, 239 };
    int16_t buf[1024];
    FILE *f;

    if (enable_filter) {
        return at2150_capture_mode_raw(path, AT2150_MODE_LP, 70, 12,
                                       AT2150_DEFAULT_VOLUME);
    }

    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_PauseAudioDevice(ym_state.dev, 1);
        SDL_LockAudioDevice(ym_state.dev);
    }

    ym_reset_for_capture();
    at2150_reset(); /* CTRL.EN = 0 -> bypass strict */

    f = fopen(path, "wb");
    if (!f) {
        if (ym_state.dev != 0) {
            SDL_UnlockAudioDevice(ym_state.dev);
            SDL_PauseAudioDevice(ym_state.dev, 0);
        }
        return -1;
    }

    ym_write_reg_unlocked(7, 0xFE);
    ym_write_reg_unlocked(8, 0x10);
    ym_write_reg_unlocked(11, 0x00);
    ym_write_reg_unlocked(12, 0x07);

    const int note_samples = (AUDIO_FREQ * 220) / 1000;
    for (int i = 0; i < 4; i++) {
        uint16_t p = notes[i];
        ym_write_reg_unlocked(0, (uint8_t)(p & 0xFF));
        ym_write_reg_unlocked(1, (uint8_t)((p >> 8) & 0x0F));
        ym_write_reg_unlocked(13, 0x09);

        int rem = note_samples;
        while (rem > 0) {
            int chunk = rem > 1024 ? 1024 : rem;
            ym_render_samples(buf, chunk);
            fwrite(buf, sizeof(int16_t), (size_t)chunk, f);
            rem -= chunk;
        }
    }

    int tail = (AUDIO_FREQ * 250) / 1000;
    ym_write_reg_unlocked(8, 0x00);
    ym_write_reg_unlocked(7, 0xFF);
    while (tail > 0) {
        int chunk = tail > 1024 ? 1024 : tail;
        ym_render_samples(buf, chunk);
        fwrite(buf, sizeof(int16_t), (size_t)chunk, f);
        tail -= chunk;
    }

    fclose(f);

    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
        SDL_PauseAudioDevice(ym_state.dev, 0);
    }
    return 0;
#else
    (void)path;
    (void)enable_filter;
    return -1;
#endif
}

/* ----------------------------------------------------------------------------
 * Live PCM dump: writes everything the SDL audio callback renders (post
 * AT2150 filter) to a raw int16 file — lets you verify "what you hear".
 * ------------------------------------------------------------------------- */

int at2150_pcm_dump_start(const char *path)
{
#ifdef STONSYNTH_HAS_SDL2
    if (at2150_pcm_dump) {
        fclose(at2150_pcm_dump);
        at2150_pcm_dump = NULL;
    }
    at2150_pcm_dump = fopen(path, "wb");
    if (!at2150_pcm_dump) {
        ec_stderr("at2150 pcm: cannot open '%s'\n", path);
        return -1;
    }
    ym_audio_init_once(); /* make sure the callback runs so the dump fills */
    ec_stderr("at2150 pcm: dumping live audio to '%s'\n", path);
    return 0;
#else
    (void)path;
    ec_stderr("at2150 pcm: audio disabled in this build\n");
    return -1;
#endif
}

void at2150_pcm_dump_stop(void)
{
#ifdef STONSYNTH_HAS_SDL2
    if (at2150_pcm_dump) {
        fclose(at2150_pcm_dump);
        at2150_pcm_dump = NULL;
        ec_stderr("at2150 pcm: dump stopped\n");
    }
#endif
}
