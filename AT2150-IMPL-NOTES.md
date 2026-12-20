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

---

# Chantier de conformité spec rev 0.2 (20/12/2026) — C1 à C6

Suite à la revue de conformité du 20/12/2026 (verdict rev 0.1 : non conforme),
les correctifs C1–C6 ont été implémentés et vérifiés. Spec rev 0.2 validée par
le propriétaire AVANT tout changement de code (C0), conversion d'entrée
`x = ym_sample << 14` confirmée.

## C1 — Suppression de l'alias YM 16–23 + double verrou SDL
- `machine/audio.c` : `at2150_reg_selected()` supprimé ; `STORE_B_ff8802()` /
  `LOAD_B_ff8800()` décodent toujours le sélecteur sur 4 bits (wrap historique,
  même si `at2150_present=1`). Plus aucun appel à `at2150_write_w()` sous le
  verrou SDL de `STORE_B_ff8802` (double verrouillage éliminé, spec 6.2).
- Offsets vérifiés dans `include/at2150.h` : CTRL = +$04, STATUS = +$0A ✓.
- Preuve : mini-TOS `wraptest` (lecture ET écriture via sélecteur 16 →
  registre YM 0, traces identiques `present on`/`off`) + suite MIDISYN.

## C2 — Baseline YM2149 (spec 3.6)
- Divideur tone : `>= p` (demi-période = TP pas → fT = 125000/TP ; ex. TP=478
  → 261,5 Hz). Divideur enveloppe : `>= eper` (fE = fMaster/(256·EP)).
  Bruit `nper*2` inchangé (correct).
- Formes 0x4–0x7 : `env_alt = 0` pour CONT=0 (montée unique puis maintien au
  niveau max 31, plus de redescente à 0).
- Nouvelle commande shell `ymbaseline` + `tools/test_ym_baseline.py` :
  21 contrôles déterministes (divideurs + 16 formes vs modèle de référence
  indépendant à formes fermées). Décisivité vérifiée par revert temporaire :
  tout échoue avec les anciens divideurs.

## C3 — Chemin filtre Q2.30 (spec 5.6/5.7, décision 2)
- Format fixe signé Q2.30 (plage ±3,9999998), stockage `int64_t`, LUT
  `llround(coef·2³⁰)`, multiplication `__int128` / 2³⁰ (troncature vers zéro),
  saturation après chaque produit puis sur v1/v2/v3 et états (`sat_q30`).
- `k = 1/Q` non saturé (k = 2,000 à r=0) ; gain VOLUME = `v << 24` (v/64,
  jusqu'à ≈ ×1,98) non saturé.
- Conversion d'entrée `x = ym_sample << 14` (~0,5 FS unipolaire), sortie
  `y >> 14` saturée int16 ; bypass inchangé.
- STATUS.CLIP (spec 4.5) : sticky sur toute saturation du chemin filtré
  (produit/état/sortie), auto-effacé par la lecture de STATUS.
  `AT2150_DEFAULT_RESONANCE` ajouté.
- Vérification (`tools/test_at2150_q30.py`) : PCM conforme à un modèle SVF
  TPT flottant indépendant (spec 5.5) à **1 LSB** près (HP r=0/1/2, LP, BP,
  extrema) ; la variante « k saturé » (ancien Q1.23) diverge de 2323 LSB ;
  CLIP sticky=1 puis auto-effacé=0 vérifiés.

## C4 — Fenêtre MMIO $FF8900 + cookie AT25 + build_midisyn.py v7/v8
- `stonxcpu/iotab.c` : `$FF8900–$FF8913` routés vers les nouveaux handlers
  `at2150_mmio_read/write` (machine/audio.c) : MOVE.B, offsets pairs,
  cookie en +$10..+$13, gating `at2150_present` (lectures → 0, écritures
  ignorées, jamais de bus error — spec 4.1), trace de test « M <off> <val> ».
- `at2150_read_w` : registre COOKIE (4 octets "AT25" en +$10..+$13).
- `build_midisyn.py` v7 : détection par cookie (4 lectures, aucune écriture),
  écritures MMIO directes (CC 7/71/74/75/76), read-modify-write sur CTRL.
- **v8 (arbitrage propriétaire)** : sonde protégée par gestionnaire de bus
  error temporaire (vecteur $08) — sur ST stock/Hatari, la lecture de $FF8910
  bus-erreur ; le handler restaure la pile sauvegardée et rejoint le chemin
  YM2149. Vérifié sous Hatari stock (`tools/test_midisyn_hatari.py` 10/10 :
  1 bus error $FF8910 attrapé, recovery prouvée, mono/unison/detune OK) et
  cross-check registres Hatari ↔ STonSynth : écritures YM des notes
  identiques sur les deux.

## C5 — Vecteurs PCM de référence (spec 7.3)
- `tools/gen_ref_vectors.py` + `tools/ym2149_ref.py` (modèle YM2149
  indépendant écrit depuis la spec 3.6) → `vectors/` (25 vecteurs +
  MANIFEST.md) :
  - `bypass_std.raw` **bit-identique** (écart 0) au modèle indépendant ;
  - les **16 formes d'enveloppe bit-identiques** au modèle ;
  - HP r=0/1/2, extrema CUTOFF/VOLUME, transition de MODE LP→HP sans reset
    d'intégrateurs : conformes au modèle SVF flottant à 1 LSB.
- Nouvelles captures C : `at2150_capture_shape_raw`,
  `at2150_capture_modeswitch_raw` + commandes shell `capshape`/`capswitch`.
- Limite documentée : Hatari ne permet pas de dump PCM déterministe headless
  (seulement AVI temps réel) ; la référence externe Hatari est utilisée au
  niveau registres (trace `--trace psg_write`).

## C6 — Non-régression (état final)
- `python3 tools/test_midisyn.py` → 41/41 (dont test 13 réécrit : CC filtre →
  MMIO $FF8900 + RMW CTRL, et test 12 renforcé : aucune écriture MMIO en
  YM2149 seul).
- `python3 tools/test_ym_baseline.py` → 21/21.
- `python3 tools/test_at2150_q30.py` → tout PASS.
- `python3 tools/gen_ref_vectors.py` → tout PASS.
- `python3 tools/test_midisyn_hatari.py` → 10/10 (ST stock, v8).
- `cmake --build build` (CMake + SDL2) → OK.
- MIDISYN.TOS v8 régénéré (2120 octets) + MIDISYN.ST reconstruit.

## Écarts STonSynth / vrai TOS-MiST signalés
1. **Stock ST/Hatari sans AT2150** : la lecture de $FF8910 provoque un bus
   error matériel (adresse non décodée). Résolu côté programme par la sonde
   protégée v8 (arbitrage propriétaire) ; côté implémentation, la spec 4.1
   impose le décodage de la fenêtre (retour 0) — à implémenter dans le core
   MiST (M3).
2. Hatari : pas de dump PCM déterministe headless → référence PCM = modèle
   indépendant Python ; référence Hatari = niveau registres.
3. Le verrou SDL audio assure l'exclusion mutuelle hôte ; sur FPGA, registre
   shadow capturé à la frontière d'échantillon (spec 5.8) — à implémenter en M3.
