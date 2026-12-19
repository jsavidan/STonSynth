# AT2150A — Notes d'implémentation STonSynth

Révision spec : 0.1
Date : 18 décembre 2026

## Modifications implémentées

### Modification 1 : CUTOFF 7 bits (0..127)

| Aspect | Spec | Implémentation | Statut |
|--------|------|----------------|--------|
| Plage registre | 0..127 | 0..127 | ✅ Conforme |
| Écritures 128..255 | Ignorées (pas de wrap/clamp) | Ignorées dans `at2150_write_w` | ✅ Conforme |
| Mapping | fc(c) = 40·(12000/40)^(c/127) | `/127.0` dans `at2150_init_luts` | ✅ Conforme |
| LUT | 128 valeurs | `svf_lut_a1[128][16]` etc. | ✅ Conforme |
| Défaut reset | Non spécifié | 80 (≈1,45 kHz) | ✅ Choix documenté |
| MIDI CC74 | Valeur directe | `build_midisyn.py` : écriture directe (suppression du ×2) | ✅ Conforme |

**Ancien défaut** : 160 avec mapping /255 → 1433 Hz
**Nouveau défaut** : 80 avec mapping /127 → 1454 Hz (quasi identique)

### Modification 2 : Registre VOLUME (makeup gain post-filtre)

| Aspect | Spec | Implémentation | Statut |
|--------|------|----------------|--------|
| Offset | AT2150_BASE + 12 (0x0C) | `AT2150_REG_VOLUME = 0x0C` | ✅ Conforme |
| Plage | 0..127 | 0..127 | ✅ Conforme |
| Écritures 128..255 | Ignorées | Ignorées dans `at2150_write_w` | ✅ Conforme |
| Gain | gain(v) = v/64 | `gain_q23 = v << 17`, `mul_q23(y, gain_q23)` | ✅ Conforme |
| Reset | 64 (gain unitaire) | `AT2150_DEFAULT_VOLUME = 64` | ✅ Conforme |
| Chemin filtré uniquement | Oui | Appliqué dans `at2150_process_sample` (appelé seulement si EN=1) | ✅ Conforme |
| Bypass bit-identique | Exigence impérative | Bypass court-circuite dans `ym_render_samples`, VOLUME non lu | ✅ Conforme |
| Arrondi | Vers zéro en Q1.23 | `mul_q23` utilise division entière (truncation) | ✅ Conforme |
| Saturation | Nominale à forte résonance+volume | `clamp_q23` + saturation int16 en sortie | ✅ Conforme, non corrigé |
| Capture atomique | Triplet (CUTOFF, RESONANCE, VOLUME) | Lus ensemble dans `ym_render_samples` sous SDL_LockAudioDevice | ✅ Conforme |
| Offset +14 et suivants | Non définis (lecture 0, écriture ignorée) | `default:` dans read_w/write_w | ✅ Conforme |
| MIDI CC7 | Channel Volume → VOLUME direct | `build_midisyn.py` : select 22, écriture directe | ✅ Conforme |

## Mapping MIDI (MIDISYN.TOS)

| CC | Fonction | Registre AT2150 | Select | Conversion |
|----|----------|-----------------|--------|------------|
| 7 | Channel Volume | VOLUME (0x0C) | 22 | Directe (0-127) |
| 74 | Brightness | CUTOFF (0x06) | 19 | Directe (0-127) |
| 71 | Resonance | RESONANCE (0x08) | 20 | >>3 (0-127 → 0-15) |
| 75 | Sound Ctrl #6 | MODE (CTRL bits 2:1) | 18 | <43=LP, 43-84=BP, >=85=HP |
| 76 | Sound Ctrl #7 | EN (CTRL bit 0) | 18 | <64=off, >=64=on |

## Tests effectués

### CUTOFF (test unitaire C)
- ✅ Reset → 80
- ✅ Écritures 0..127 acceptées
- ✅ Écritures 128/200/255 ignorées (valeur précédente conservée)
- ✅ Limites 0 (40 Hz) et 127 (12000 Hz)
- ✅ Mapping fc(c) = 40·300^(c/127) vérifié numériquement

### VOLUME (test unitaire C)
- ✅ Reset → 64 (gain unitaire)
- ✅ Écritures 0..127 acceptées
- ✅ Écritures 128/200/255 ignorées
- ✅ Offset +14 et suivants non définis (lecture 0)
- ✅ Calcul gain Q1.23 : v<<17 → gain=v/64 vérifié

### Non-régression
- ✅ Tests CUTOFF passent après ajout VOLUME
- ✅ Compilation projet complet (CMake + SDL2) sans erreur
- ✅ MIDISYN.TOS régénéré (1004 bytes, nouveau label cc_vol)

## Divergences spec / implémentation

**Aucune divergence connue.**

Points d'attention :
- La spec ne définit pas de valeur de reset pour CUTOFF. Choix : 80 (≈1,45 kHz), équivalent fréquentiel de l'ancien défaut 160:/255.
- La capture atomique du triplet repose sur le verrou SDL audio (`SDL_LockAudioDevice`) qui garantit l'exclusion mutuelle entre le callback audio et les écritures registres. Sur FPGA, cela devra être implémenté par un registre shadow capturé à la frontière d'échantillon.

## Fichiers modifiés

| Fichier | Modifications |
|---------|---------------|
| `include/at2150.h` | REG_VOLUME, VOLUME_MAX, DEFAULT_VOLUME, CUTOFF_MAX, DEFAULT_CUTOFF=80, prototype capture avec volume |
| `machine/audio.c` | LUTs 128 entrées, mapping /127, champ volume, gain DSP, read/write VOLUME, captures avec volume |
| `shell/ui.c` | Commande `vol`, status avec volume, captures mise à jour |
| `build_midisyn.py` | CC7→VOLUME (select 22), CC74 sans ×2, DEFAULT_CUTOFF=80 |
