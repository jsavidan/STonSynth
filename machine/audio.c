/*
 * audio.c - YM2149 PSG emulation with SDL2 output
 *
 * Taken from STonX (C) 1994-1997 Marinos Yannikos & Martin D. Griffiths
 * Modified for STonC (C) 1998-2002 Laurent Vogel
 * YM2149 synthesis & SDL2 backend added for STonSynth
 * Covered by the GPL version 2 or later; see COPYING for details
 */

#ifdef STONSYNTH_HAS_SDL2
#include <SDL.h>
#endif
#include "mem.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include "utils.h"
#include "io.h"  /* write_parallel() */



extern int snd_porta;   /* defined in fdc.c */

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

/* Atari ST YM2149 master clock = 2 MHz -> internal step clock = 2 MHz / 8 = 250 kHz */
#define YM_CLOCK        2000000.0
#define YM_STEP_CLOCK   (YM_CLOCK / 8.0)
#define AUDIO_FREQ      44100

/* 32-step YM2149 logarithmic DAC table scaled to [0..10500] per channel (avoids clipping on 3 voices) */
static const int16_t ym_level[32] = {
       0,   15,   22,   31,   44,   62,   88,  125,
     177,  250,  354,  500,  707, 1000, 1414, 2000,
    2828, 4000, 5657, 8000, 9000, 9500, 9800,10000,
   10100,10200,10300,10350,10400,10450,10480,10500
};

static struct {
    SDL_AudioDeviceID dev;
    int initialized;

    /* Tone counters & states (A, B, C) */
    uint32_t tone_cnt[3];
    uint8_t  tone_out[3];

    /* Noise generator (17-bit LFSR) */
    uint32_t noise_cnt;
    uint32_t noise_lfsr;
    uint8_t  noise_out;

    /* Envelope generator */
    uint32_t env_cnt;
    uint8_t  env_step;      /* 0..31 */
    int8_t   env_dir;       /* +1 or -1 */
    uint8_t  env_hold;
    uint8_t  env_alt;
    uint8_t  env_holding;

    /* Fractional clock accumulator for resampling 250 kHz -> 44.1 kHz */
    double   clock_accum;
} ym_state;

static void ym_envelope_reset(void)
{
    uint8_t shape = Snd.YM_Envelope_shape & 0x0f;
    ym_state.env_cnt = 0;
    ym_state.env_step = 0;
    ym_state.env_holding = 0;

    /* Bit 2 = Attack (1: count up 0->31, 0: count down 31->0) */
    if (shape & 0x04) {
        ym_state.env_dir = 1;
    } else {
        ym_state.env_dir = -1;
    }

    /* Bit 3 = Continue (0: single cycle then hold 0) */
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
    if (ym_state.env_dir > 0) {
        return ym_state.env_step;
    } else {
        return 31 - ym_state.env_step;
    }
}

static void ym_step_250khz(void)
{
    uint32_t period[3];
    period[0] = ((Snd.YM_ChannelA.crsetune & 0x0f) << 8) | (Snd.YM_ChannelA.finetune & 0xff);
    period[1] = ((Snd.YM_ChannelB.crsetune & 0x0f) << 8) | (Snd.YM_ChannelB.finetune & 0xff);
    period[2] = ((Snd.YM_ChannelC.crsetune & 0x0f) << 8) | (Snd.YM_ChannelC.finetune & 0xff);

    /* 1. Tone generators */
    for (int ch = 0; ch < 3; ch++) {
        uint32_t p = (period[ch] == 0) ? 1 : period[ch];
        ym_state.tone_cnt[ch]++;
        if (ym_state.tone_cnt[ch] >= p * 2) {
            ym_state.tone_cnt[ch] = 0;
            ym_state.tone_out[ch] ^= 1;
        }
    }

    /* 2. Noise generator (17-bit LFSR: taps at bit 0 and bit 3) */
    uint32_t nper = Snd.YM_NoiseControl & 0x1f;
    if (nper == 0) nper = 1;
    ym_state.noise_cnt++;
    if (ym_state.noise_cnt >= nper * 2) {
        ym_state.noise_cnt = 0;
        uint32_t bit = ((ym_state.noise_lfsr >> 0) ^ (ym_state.noise_lfsr >> 3)) & 1;
        ym_state.noise_lfsr = (ym_state.noise_lfsr >> 1) | (bit << 16);
        ym_state.noise_out = ym_state.noise_lfsr & 1;
    }

    /* 3. Envelope generator */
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

static void ym_audio_callback(void *userdata, Uint8 *stream, int len)
{
    (void)userdata;
    int16_t *out = (int16_t *)stream;
    int samples = len / (int)sizeof(int16_t);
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
            /* Mixer bits: 0..2 = Tone disable (active low), 3..5 = Noise disable (active low) */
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
        out[i] = (int16_t)mix;
    }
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
    Snd.YM_MixerControl = 0xff; /* All channels muted by default */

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

#endif /* STONSYNTH_HAS_SDL2 */

/*
 * Hardware Register emulation functions
 */

B LOAD_B_ff8800(void)
{
    switch (YM_select)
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

B LOAD_B_ff8801(void)
{
    return (B) 0xff;
}

B LOAD_B_ff8802(void)
{
    return (B) 0;
}

B LOAD_B_ff8803(void)
{
    return (B) 0xff;
}

void STORE_B_ff8800(B v)
{
    YM_select = v & 15;
}

void STORE_B_ff8801(B v)
{
    UNUSED(v);
}

void STORE_B_ff8802(B v)
{
#ifdef STONSYNTH_HAS_SDL2
    ym_audio_init_once();
    if (ym_state.dev != 0) {
        SDL_LockAudioDevice(ym_state.dev);
    }
#endif

    switch (YM_select)
    {
        case 0:
            Snd.YM_ChannelA.finetune = v & 0xff;
            break;
        case 1:
            Snd.YM_ChannelA.crsetune = v & 0x0f;
            break;
        case 2:
            Snd.YM_ChannelB.finetune = v & 0xff;
            break;
        case 3:
            Snd.YM_ChannelB.crsetune = v & 0x0f;
            break;
        case 4:
            Snd.YM_ChannelC.finetune = v & 0xff;
            break;
        case 5:
            Snd.YM_ChannelC.crsetune = v & 0x0f;
            break;
        case 6:
            Snd.YM_NoiseControl = v & 0x1f;
            break;
        case 7:
            Snd.YM_MixerControl = v & 0xff;
            break;
        case 8:
            Snd.YM_ChannelA.amplitude = v & 0x1f;
            break;
        case 9:
            Snd.YM_ChannelB.amplitude = v & 0x1f;
            break;
        case 10:
			Snd.YM_ChannelC.amplitude = v & 0x1f;
			break;
		case 11:
			Snd.YM_Envelope_fine_period = v & 0xff;
			break;
		case 12:
			Snd.YM_Envelope_crse_period = v & 0xff;
			break;
		case 13:
			Snd.YM_Envelope_shape = v & 0x0f;
			Snd.YM_flag = 1;
#ifdef STONSYNTH_HAS_SDL2
			ym_envelope_reset();
			Snd.YM_flag = 0;
#endif
			break;
		case 14:
			snd_porta = v;
			break;
		case 15:
			Snd.IO_PortB = v;
			write_parallel(v);
			break;
	}
#ifdef STONSYNTH_HAS_SDL2
	if (ym_state.dev != 0) {
		SDL_UnlockAudioDevice(ym_state.dev);
	}
#endif
}
void STORE_B_ff8803(B v)
{
UNUSED(v);
}
/*
 * Builtin YM2149 test routine (plays a C major arpeggio with hardware envelope)
 */
static void ym_write_reg(uint8_t reg, uint8_t val)
{
    STORE_B_ff8800((B)reg);
    STORE_B_ff8802((B)val);
}

void ym_audio_test(void)
{
#ifdef STONSYNTH_HAS_SDL2
    /* Tone periods for 2 MHz YM2149 clock: P = 2000000 / (16 * freq) */
    /* C4 (261.6 Hz) = 478, E4 (329.6 Hz) = 379, G4 (392.0 Hz) = 319, C5 (523.3 Hz) = 239 */
    static const uint16_t notes[4] = { 478, 379, 319, 239 };

    ym_audio_init_once();

    /* Enable Tone A only (bit 0 = 0, others = 1 -> 0xFE) */
    ym_write_reg(7, 0xFE);
    /* Channel A amplitude controlled by hardware envelope (bit 4 = 1 -> 0x10) */
    ym_write_reg(8, 0x10);
    /* Envelope period (~220 ms decay: 0x0700 * 16 / 250000 = ~115 ms, doubled -> ~230 ms) */
    ym_write_reg(11, 0x00);
    ym_write_reg(12, 0x07);

    for (int i = 0; i < 4; i++) {
        uint16_t p = notes[i];
        ym_write_reg(0, (uint8_t)(p & 0xFF));        /* Channel A fine tune */
        ym_write_reg(1, (uint8_t)((p >> 8) & 0x0F)); /* Channel A coarse tune */
        ym_write_reg(13, 0x09);                      /* Envelope shape: single decay & hold 0 */
        SDL_Delay(220);
    }

    /* Hold last note slightly longer then mute all channels */
    SDL_Delay(250);
    ym_write_reg(8, 0x00);
    ym_write_reg(7, 0xFF);
#else
    fprintf(stderr, "STonSynth: audio disabled (rebuild with -DSTONSYNTH_ENABLE_AUDIO=ON)\n");
#endif
}
