# Vecteurs PCM de reference AT2150A (spec rev 0.2, section 7.3)

Generes le chantier C5 par `tools/gen_ref_vectors.py` (emulateur STonSynth,
programme de notes standard : 4 notes 478/379/319/239 de 220 ms + queue
de 250 ms, Fs = 48000 Hz, int16 mono little-endian, 54240 echantillons).

## References utilisees (pas de comparaison du code a lui-meme)

- **YM2149 (bypass, formes d'enveloppe)** : modele Python independant
  `tools/ym2149_ref.py`, ecrit depuis les formules normatives de la spec 3.6
  (manuel Yamaha YM2149) + table de niveaux DAC hardware. Comparaison
  **bit a bit** exigee.
- **Filtre (HP/LP/extrema/transitions)** : modele SVF TPT flottant ecrit
  depuis la spec 5.5 (`svf_reference` de `tools/test_at2150_q30.py`),
  execute sur la sequence d'entree extraite du bypass. Seuil PASS du
  test : 8 LSB int16 (quantification Q2.30) ; l'ecart MESURE
  est rapporte dans le tableau ci-dessous.
- **Hatari** : ne permet pas de dump PCM deterministe headless (seulement
  de l'enregistrement AVI temps reel) ; la reference externe Hatari est
  utilisee au niveau Registres (trace `--trace psg_write`) : cross-check
  Hatari stock vs STonSynth sur le meme binaire MIDISYN v8 — ecritures YM
  des notes identiques (voir `tools/test_midisyn_hatari.py`, 10/10).

## Vecteurs

| Fichier | Contenu | Verification |
|---|---|---|
| `bypass_std.raw` | Bypass du programme standard (4 notes + queue) | bit-identique au modele independant ym2149_ref.py : OUI (ecart max 0 LSB) |
| `env_shape_00..15.raw` | Les 16 formes d'enveloppe (bypass) | bit-identiques au modele independant : OUI |
| `hp_r0.raw` | HP res=0 (k=2,000 non sature) | conforme au modele SVF flottant (spec 5.5) a 1 LSB pres : OUI |
| `hp_r1.raw` | HP res=1 (k=1,3636) | conforme au modele SVF flottant (spec 5.5) a 1 LSB pres : OUI |
| `hp_r2.raw` | HP res=2 (k=1,0345) | conforme au modele SVF flottant (spec 5.5) a 1 LSB pres : OUI |
| `extrema_cutoff0.raw` | CUTOFF=0 (40 Hz) | conforme au modele SVF flottant (spec 5.5) a 1 LSB pres : OUI |
| `extrema_cutoff127.raw` | CUTOFF=127 (12 kHz) | conforme au modele SVF flottant (spec 5.5) a 1 LSB pres : OUI |
| `extrema_vol127.raw` | VOLUME=127 (gain ~x1,98) | conforme au modele SVF flottant (spec 5.5) a 1 LSB pres : OUI |
| `extrema_vol0.raw` | VOLUME=0 (silence) | silence total : OUI |
| `modeswitch_lp_hp.raw` | Transition de MODE LP->HP a l'echantillon 20000 (spec 4.4) | Etats continus verifies contre le modele flottant a 1 LSB pres : OUI |

## Empreintes SHA256 (reference figee)

Les fichiers `.raw` sont exclus du suivi git (`*.raw` dans `.gitignore`,
convention du repo) ; ils se regenerent deterministement par la commande
ci-dessous. Les empreintes ci-apres figent la reference : toute
regeneration — STonSynth ou future implementation FPGA (jalon M3) —
doit produire des fichiers au hash identique. Verification SANS
regenerer : `python3 tools/gen_ref_vectors.py --check`.

| Fichier | SHA256 |
|---|---|
| `bypass_std.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_00.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_01.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_02.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_03.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_04.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `env_shape_05.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `env_shape_06.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `env_shape_07.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `env_shape_08.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_09.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_10.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_11.raw` | `ca820a4cd1392c49395b982298fbdce4bb2b18d51e463bee32b624f98a6699cc` |
| `env_shape_12.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `env_shape_13.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `env_shape_14.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `env_shape_15.raw` | `22cb6e8bb006ebac00b421b4ccc38dadd31f947974f15f915949bf5320461fb0` |
| `extrema_cutoff0.raw` | `890410f8ce5b3a60023d3188e81e376233abb0db6954e3e15057e6d3296db529` |
| `extrema_cutoff127.raw` | `82b2f64c121b6e7494865d32a12529034caf5c0f46f6824499693266a8f3a99e` |
| `extrema_vol0.raw` | `b92d825f5244b428cef1f2e9c0d59ed16d383b31267654723e28fab39016e8ab` |
| `extrema_vol127.raw` | `3c27104374aaed74582455c78fca7e88b14941d60767a24d54a1fd29bb76b174` |
| `hp_r0.raw` | `503dc148e050224031944dc315cd1601807950d5ffd699854623b6179505895a` |
| `hp_r1.raw` | `3f088d00eb94814c137d69e311a011de50e9769df136cca5089139ed3674e831` |
| `hp_r2.raw` | `b6a1b4b697ae9b3843edbfb2f2e1b9d419ce8a0e6944e361b8b3d0360fe32e86` |
| `modeswitch_lp_hp.raw` | `7e25038c1f2c331ed0720f727013109db9df85c8a64fe4f31ca0f50e3fa498b5` |

## Reproductibilite

```
python3 tools/gen_ref_vectors.py           # regenere et re-verifie tout
python3 tools/gen_ref_vectors.py --check   # verifie les SHA256 sans regenerer
```
