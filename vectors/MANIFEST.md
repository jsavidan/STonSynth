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
  execute sur la sequence d'entree extraite du bypass. Tolerance
  8 LSB int16 (quantification Q2.30).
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

## Reproductibilite

```
python3 tools/gen_ref_vectors.py     # regenere et re-verifie tout
```

Note : les fichiers `.raw` sont exclus du suivi git (`*.raw` dans `.gitignore`,
convention du repo) ; ils se regenerent deterministement par la commande
ci-dessus. Seul le present MANIFEST est versionne.
