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
#define AT2150_REG_COOKIE      0x10u   /* +$10..+$13 : 4 octets ASCII "AT25" */

/* Fenêtre MMIO indépendante (spec rev 0.2 section 4.1, figée) */
#define AT2150_MMIO_BASE       0xFF8900u

/* Cookie matériel AT25 (spec rev 0.2 section 4.9, figé) : registre COOKIE en
 * lecture seule, 4 octets à base+$10..$13, ASCII "AT25" ($41 $54 $32 $35),
 * 0 si absent (gating fait au câblage de la fenêtre, spec 4.1). */
#define AT2150_COOKIE_STR      "AT25"

/* Masques CTRL */
#define AT2150_CTRL_EN_MASK    0x01u
#define AT2150_CTRL_MODE_MASK  0x06u
#define AT2150_CTRL_MODE_SHIFT 1u

/* Masques STATUS (lecture seule, spec rev 0.2 section 4.5) */
#define AT2150_STATUS_EN_MASK    0x01u   /* miroir de CTRL.EN */
#define AT2150_STATUS_CLIP_MASK  0x02u   /* sticky, auto-efface a la lecture */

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

/* RESONANCE : plage 0..15 (bits 3:0). Reset = 0 (spec rev 0.2 section 3.2,
 * macro figée AT2150_DEFAULT_RESONANCE). Mapping Q(r) = 0,5 + 3,5*r/15. */
#define AT2150_DEFAULT_RESONANCE 0u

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
void ym_baseline_test(void);   /* baseline YM2149 normative (spec 3.6) : divideurs + 16 formes */
void at2150_audio_test(void);

/* Dump des registres YM2149 ombrés (périodes/volumes/mixeur) sur la console
 * de messages — commande shell « ymdump », utilisé par les tests MIDISYN. */
void ym_dump_state(void);

/* Presence of the AT2150A (1) or a plain YM2149 (0).
 * Spec rev 0.2: never affects the historical YM ports $FF8800/$FF8802
 * (selectors always wrap to 4 bits); gates the independent MMIO window
 * $FF8900 only (reads return 0 / writes ignored when absent, spec 4.1).
 * Controllable from the shell : "at2150 present on|off". */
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
/* Vecteurs de référence C5 (spec rev 0.2 section 7.3) */
int at2150_capture_shape_raw(const char *path, uint8_t shape);
int at2150_capture_modeswitch_raw(const char *path, uint8_t cutoff,
                                  uint8_t resonance, uint8_t volume,
                                  long switch_at);
/* Transition EN 0->1 avec reset des intégrateurs (spec rev 0.2 section 3.4) —
 * test automatisé de la passe M1/M2-bis (tools/test_at2150_regs.py) */
int at2150_capture_enswitch_raw(const char *path, uint8_t cutoff,
                                uint8_t resonance, uint8_t volume,
                                long off_at, long on_at);

#ifdef __cplusplus
}
#endif

#endif /* STONSYNTH_AT2150_H */
