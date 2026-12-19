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


/* Q1.23 fixed-point constants */
#define Q23_SHIFT              23
#define Q23_ONE                (1 << Q23_SHIFT)         /* 8388608 */
#define Q23_MAX                ((1 << Q23_SHIFT) - 1)   /*  8388607 */
#define Q23_MIN                (-(1 << Q23_SHIFT))      /* -8388608 */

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

    /* SVF TPT integrator states in Q1.23 */
    int32_t ic1eq;
    int32_t ic2eq;
} AT2150_State;

static AT2150_State at2150_state;

/* Machine configuration: is the AT2150A (instead of a plain YM2149) wired
 * on the PSG ports? When 0, select values >= 16 on $FF8800 wrap to 4 bits
 * like a real YM2149 and no AT2150 register is reachable from the 68000.
 * Toggle from the shell with "at2150 present on|off". */
int at2150_present = 1;

#ifdef STONSYNTH_HAS_SDL2

/* Precomputed LUTs in Q1.23 (no trig/div in realtime audio callback).
 * CUTOFF is 7-bit (0..127) per AT2150A spec rev 0.1 section 5.2. */
static int32_t svf_lut_a1[128][16];
static int32_t svf_lut_a2[128][16];
static int32_t svf_lut_a3[128][16];
static int32_t svf_lut_k[16];
static int     svf_luts_ready = 0;

static FILE *at2150_pcm_dump = NULL;

static inline int32_t clamp_q23(int64_t v)
{
    if (v > Q23_MAX) return Q23_MAX;
    if (v < Q23_MIN) return Q23_MIN;
    return (int32_t)v;
}

static inline int32_t mul_q23(int32_t a, int32_t b)
{
    int64_t prod = (int64_t)a * (int64_t)b;
    return clamp_q23(prod / Q23_ONE);
}

static void at2150_init_luts(void)
{
    if (svf_luts_ready) return;

    const double fs = (double)AUDIO_FREQ;
    const double ratio = 12000.0 / 40.0;

    for (int r = 0; r < 16; r++) {
        double Q = 0.5 + 3.5 * ((double)r / 15.0);
        double k = 1.0 / Q;
        svf_lut_k[r] = clamp_q23((int64_t)llround(k * (double)Q23_ONE));

        for (int c = 0; c < 128; c++) {
            /* Spec 5.2: fc(c) = 40 * (12000/40)^(c/127), c in [0,127] */
            double fc = 40.0 * pow(ratio, (double)c / 127.0);
            double g  = tan((M_PI * fc) / fs);
            double a1 = 1.0 / (1.0 + g * (g + k));
            double a2 = g * a1;
            double a3 = g * a2;

            svf_lut_a1[c][r] = clamp_q23((int64_t)llround(a1 * (double)Q23_ONE));
            svf_lut_a2[c][r] = clamp_q23((int64_t)llround(a2 * (double)Q23_ONE));
            svf_lut_a3[c][r] = clamp_q23((int64_t)llround(a3 * (double)Q23_ONE));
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
    int32_t x = ((int32_t)ym_sample) << 7;

    /* Bound cutoff to valid LUT range (0..127) for safety */
    uint8_t c = cutoff & 0x7f;
    uint8_t r = resonance & 0x0f;

    int32_t a1 = svf_lut_a1[c][r];
    int32_t a2 = svf_lut_a2[c][r];
    int32_t a3 = svf_lut_a3[c][r];
    int32_t k  = svf_lut_k[r];

    int32_t ic1eq = at2150_state.ic1eq;
    int32_t ic2eq = at2150_state.ic2eq;

    int32_t v3 = clamp_q23((int64_t)x - (int64_t)ic2eq);
    int32_t v1 = clamp_q23((int64_t)mul_q23(a1, ic1eq) + (int64_t)mul_q23(a2, v3));
    int32_t v2 = clamp_q23((int64_t)ic2eq + (int64_t)mul_q23(a2, ic1eq) + (int64_t)mul_q23(a3, v3));

    at2150_state.ic1eq = clamp_q23(((int64_t)v1 << 1) - (int64_t)ic1eq);
    at2150_state.ic2eq = clamp_q23(((int64_t)v2 << 1) - (int64_t)ic2eq);

    int32_t y;
    switch (mode) {
        case AT2150_MODE_LP:
            y = v2;
            break;
        case AT2150_MODE_BP:
            y = v1;
            break;
        case AT2150_MODE_HP:
            y = clamp_q23((int64_t)x - (int64_t)mul_q23(k, v1) - (int64_t)v2);
            break;
        default:
            y = v2;
            break;
    }

    /* Spec 4.10: makeup gain post-filtre, gain(v) = v/64.
     * En Q1.23: gain_q23 = v << 17 (64 << 17 = Q23_ONE = gain unitaire).
     * Appliqué sur le chemin filtré uniquement ; arrondi vers zéro via
     * mul_q23, puis saturation de sortie (spec 5.6). Saturation nominale
     * à forte résonance + fort volume : comportement attendu, non corrigé. */
    int32_t gain_q23 = ((int32_t)(volume & 0x7f)) << 17;
    y = mul_q23(y, gain_q23);

    int32_t out = y >> 7;
    if (out > 32767) out = 32767;
    if (out < -32768) out = -32768;
    return (int16_t)out;
}

#endif /* STONSYNTH_HAS_SDL2 */

/* Reset AT2150A state (called on hardware reset) */
void at2150_reset(void)
{
    at2150_state.ctrl      = 0; /* EN = 0 (bypass), MODE = 0 (LP) */
    /* cutoff=0 correspond à fc = 40 Hz (mapping fc = 40·300^(c/127)) :
     * un passe-bas y est quasi inaudible (-41 dB). Défaut audible dans
     * les 3 modes (LP -1,5 dB, BP/HP -10 dB sur une carrée 440 Hz). */
    at2150_state.cutoff    = AT2150_DEFAULT_CUTOFF;
    at2150_state.resonance = 0;
    at2150_state.volume    = AT2150_DEFAULT_VOLUME; /* 64 = gain unitaire */
    at2150_state.prev_en   = 0;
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
        ym_state.env_hold = 1;
        ym_state.env_alt = (shape & 0x04) ? 1 : 0;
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
        if (ym_state.tone_cnt[ch] >= p * 2) {
            ym_state.tone_cnt[ch] = 0;
            ym_state.tone_out[ch] ^= 1;
        }
    }

    uint32_t nper = Snd.YM_NoiseControl & 0x1f;
    if (nper == 0) nper = 1;
    ym_state.noise_cnt++;
    if (ym_state.noise_cnt >= nper * 2) {
        ym_state.noise_cnt = 0;
        uint32_t bit = ((ym_state.noise_lfsr >> 0) ^ (ym_state.noise_lfsr >> 3)) & 1;
        ym_state.noise_lfsr = (ym_state.noise_lfsr >> 1) | (bit << 16);
        ym_state.noise_out = ym_state.noise_lfsr & 1;
    }

    uint32_t eper = ((Snd.YM_Envelope_crse_period & 0xff) << 8) | (Snd.YM_Envelope_fine_period & 0xff);
    if (eper == 0) eper = 1;
    ym_state.env_cnt++;
    if (ym_state.env_cnt >= eper * 2) {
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
    switch (offset) {
        case AT2150_REG_ID:        return (uint16_t)AT2150_ID_VALUE;
        case AT2150_REG_REV:       return (uint16_t)AT2150_REV_VALUE;
        case AT2150_REG_CTRL:      return (uint16_t)(at2150_state.ctrl & 0x07);
        case AT2150_REG_CUTOFF:    return (uint16_t)at2150_state.cutoff;
        case AT2150_REG_RESONANCE: return (uint16_t)(at2150_state.resonance & 0x0f);
        case AT2150_REG_STATUS:    return (uint16_t)(at2150_state.ctrl & AT2150_CTRL_EN_MASK);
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

/* AT2150A extension registers are reached through the classic YM ports:
 * writing a select value of 16+k to $FF8800 selects AT2150 register k
 * (16-bit registers at byte offsets 2*k). A plain YM2149 only decodes 4
 * address bits and wraps, which is what makes the detection possible. */
#define AT2150_SELECT_BASE 16
#define AT2150_SELECT_COUNT 8

static int at2150_reg_selected(void)
{
    return at2150_present
        && YM_select >= AT2150_SELECT_BASE
        && YM_select < AT2150_SELECT_BASE + AT2150_SELECT_COUNT;
}

B LOAD_B_ff8800(void)
{
    if (at2150_reg_selected())
        return (B)(at2150_read_w((YM_select - AT2150_SELECT_BASE) * 2) & 0xff);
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
 * the raw $FF8800 value; YM2149 registers are 0..15, AT2150A extension
 * registers are 16..23). The file is fflush()ed after each line so a test
 * can read it while the emulator keeps running. This gives automated tests
 * a complete, ordered record of the register writes made by the emulated
 * 68000 program, without the interactive console.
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

    if (at2150_reg_selected()) {
        /* cast through uint8_t: B is plain char (signed on some targets) */
        at2150_write_w((YM_select - AT2150_SELECT_BASE) * 2, (uint16_t)(uint8_t)v);
    } else {
        ym_write_reg_unlocked((uint8_t)(YM_select & 15), (uint8_t)v);
    }

#ifdef STONSYNTH_HAS_SDL2
    if (ym_state.dev != 0) {
        SDL_UnlockAudioDevice(ym_state.dev);
    }
#endif
}

void STORE_B_ff8803(B v) { UNUSED(v); }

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
