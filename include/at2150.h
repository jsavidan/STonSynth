#ifndef STONSYNTH_AT2150_H
#define STONSYNTH_AT2150_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Offsets MMIO (16-bit aligned, big-endian) */
#define AT2150_REG_ID          0x00u
#define AT2150_REG_REV         0x02u
#define AT2150_REG_CTRL        0x04u
#define AT2150_REG_CUTOFF      0x06u
#define AT2150_REG_RESONANCE   0x08u
#define AT2150_REG_STATUS      0x0Au
#define AT2150_REG_VOLUME      0x0Cu

/* Masques CTRL */
#define AT2150_CTRL_EN_MASK    0x01u
#define AT2150_CTRL_MODE_MASK  0x06u
#define AT2150_CTRL_MODE_SHIFT 1u

/* Modes SVF */
#define AT2150_MODE_LP         0u
#define AT2150_MODE_BP         1u
#define AT2150_MODE_HP         2u

/* Identifiants matériels */
#define AT2150_ID_VALUE        0x50u
#define AT2150_REV_VALUE       0x01u

/* CUTOFF : plage 0..127 (7 bits, aligné MIDI CC).
 * Écritures 128..255 ignorées (registre inchangé).
 * Mapping : fc(c) = 40 * (12000/40)^(c/127), c in [0,127].
 * CUTOFF=0 -> 40 Hz, CUTOFF=127 -> 12000 Hz, progression logarithmique. */
#define AT2150_CUTOFF_MAX      127u

/* Cutoff par défaut au reset : 80 ≈ 1,4 kHz (fc = 40·300^(c/127)).
 * cutoff=0 = 40 Hz → passe-bas quasi inaudible (-41 dB) : à éviter. */
#define AT2150_DEFAULT_CUTOFF  80u

/* VOLUME : plage 0..127 (7 bits, aligné MIDI CC7).
 * Gain = v/64. Reset = 64 (gain unitaire). 0 = silence, 127 ≈ +6 dB.
 * Écritures 128..255 ignorées. Appliqué sur le chemin filtré uniquement. */
#define AT2150_VOLUME_MAX      127u
#define AT2150_DEFAULT_VOLUME  64u

/* Dump PCM live de la sortie audio (post-filtre) vers un fichier raw
 * int16 — commande shell : « at2150 pcm <fichier> » / « at2150 pcm off ». */
int  at2150_pcm_dump_start(const char *path);
void at2150_pcm_dump_stop(void);

/* Cycle de vie & tests intégrés */
void at2150_reset(void);
void ym_audio_test(void);
void at2150_audio_test(void);

/* Dump des registres YM2149 ombrés (périodes/volumes/mixeur) sur la console
 * de messages — commande shell « ymdump », utilisé par les tests MIDISYN. */
void ym_dump_state(void);

/* Présence de l'AT2150A sur les ports PSG (1) ou YM2149 simple (0).
 * Contrôlable depuis le shell : "at2150 present on|off". */
extern int at2150_present;

/* Accès registres (prêts pour le câblage MMIO) */
uint16_t at2150_read_w(uint32_t offset);
void     at2150_write_w(uint32_t offset, uint16_t val);

/* Capture déterministe (bypass si enable == 0, sinon mode SVF) */
int at2150_capture_ymtest_raw(const char *path, int enable_filter);
int at2150_capture_mode_raw(const char *path,
                             uint8_t mode,
                             uint8_t cutoff,
                             uint8_t resonance,
                             uint8_t volume);

#ifdef __cplusplus
}
#endif

#endif /* STONSYNTH_AT2150_H */
