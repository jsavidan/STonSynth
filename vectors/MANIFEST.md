# Vecteurs PCM de référence AT2150A — DOMAINE FPGA 2 MHz (spec 0.3)

Générés par `tools/gen_ref_vectors.py` depuis le modèle de référence
« matériau-réaliste » `tools/at2150_model.py` (arithmétique 'fpga' :
LUT partielle a1 delta 27 bits + g(c) 128×26 bits + k 16×33 bits =
59 152 bits ≈ 8 M9K ; a2 = (g·a1)>>30 puis a3 = (g·a2)>>30, produits
chaînés dans l'ordre du HDL). Arbitrages propriétaire du 21/12/2026.

## Domaine (figé)

- **Fs = 2000000 Hz** — cadence native du chemin audio YM du core
  MiST (qualifiée par inspection HDL : `audio.v` `.CLK(clk_2)`,
  `YM2149_volmix.vhd` `p_op_mixer` mis à jour à chaque front montant).
- Format `.raw` : int16 mono little-endian (inchangé).
- Longueur : **2260000 échantillons** par vecteur, UNIFORME pour les 25
  (condition du cross-check sur préfixe autorisé en M3.5).
- Entrée des vecteurs filtrés : mix YM unipolaire int16 du programme
  standard rendu à 2 MHz par le modèle YM indépendant
  `tools/ym2149_ref.py` (AUDIO_FREQ = 2 MHz) ; convention
  **x = ym16 << 14** (identique à l'émulateur, spec 5.7).
- Sortie filtrée : **y >> 14 saturée int16** (conversion de sortie spec
  5.6/5.7, décalage arithmétique).
- Vecteur modeswitch : bascule LP->HP à l'échantillon 833333
  (mise à l'échelle de 20000 échantillons à 48 kHz).

## Rôle et cross-check FPGA (jalon M3.5)

Ces vecteurs sont la référence de l'instrument. Le cross-check FPGA
pilote le DUT filtre en simulation avec la séquence x des vecteurs
(x = ym16 << 14) et compare la sortie **bit-exact**, sans tolérance
(spec 5.6 stricte : mêmes vecteurs PCM). Vérification d'intégrité du
set : `python3 tools/gen_ref_vectors.py --check` (SHA256 ci-dessous).
Cross-check sur préfixe autorisé si la simulation complète est trop
lente : longueur uniforme 2260000 documentée ci-dessus.

## Émulateur (plateforme de développement, inchangé)

L'émulateur STonSynth reste inchangé (LUT complète, rendu 48 kHz).
Son écart avec le présent set est assumé et documenté : ≤ 1 LSB int16
mesuré à 48 kHz (`python3 tools/at2150_model.py --gap48k`). Sa
conformité continue d'être portée par les suites existantes
(`tools/test_at2150_q30.py`, `tools/test_at2150_regs.py`,
`tools/test_midisyn.py`, `tools/test_midisyn_hatari.py`,
`tools/test_ym_baseline.py`, `tools/test_wraptest.py`), indépendantes
de vectors/.

## Ancien set 48 kHz (archive figée)

L'ancien set 48 kHz (captures émulateur, chantier C5) est figé dans
`vectors-48k-archive/` — pas de double maintenance. La preuve C5/C6
déjà validée reste dans l'historique git : commits `3cba48d`
("chantier de conformité spec rev 0.2 (C0-C6)") et `dffff38`
("passe de consolidation M1/M2-bis"), dont le MANIFEST 48 kHz avec
empreintes SHA256.

## Vecteurs

| Fichier | Contenu | Vérification |
|---|---|---|
| `bypass_std.raw` | Bypass du programme standard (4 notes 478/379/319/239 de 220 ms + queue 250 ms), rendu 2 MHz — séquence d'entrée x des vecteurs filtrés (x = ym16 << 14) | modèle YM indépendant ym2149_ref.py à 2 MHz (n=2260000, max=10500) |
| `env_shape_00..15.raw` | Les 16 formes d'enveloppe (bypass), rendues 2 MHz | modèle YM indépendant ym2149_ref.py à 2 MHz, longueur uniforme n=2260000 : OUI |
| `hp_r0.raw` | HP res=0 (k=2,000 non saturé) | modèle matériau-réaliste at2150_model.py (arith fpga, Fs=2 MHz) — référence du cross-check FPGA bit-exact [clip chemin=0, sat sortie=0] |
| `hp_r1.raw` | HP res=1 (k=1,3636) | modèle matériau-réaliste at2150_model.py (arith fpga, Fs=2 MHz) — référence du cross-check FPGA bit-exact [clip chemin=0, sat sortie=0] |
| `hp_r2.raw` | HP res=2 (k=1,0345) | modèle matériau-réaliste at2150_model.py (arith fpga, Fs=2 MHz) — référence du cross-check FPGA bit-exact [clip chemin=0, sat sortie=0] |
| `extrema_cutoff0.raw` | CUTOFF=0 (40 Hz) | modèle matériau-réaliste at2150_model.py (arith fpga, Fs=2 MHz) — référence du cross-check FPGA bit-exact [clip chemin=0, sat sortie=0] |
| `extrema_cutoff127.raw` | CUTOFF=127 (12 kHz) | modèle matériau-réaliste at2150_model.py (arith fpga, Fs=2 MHz) — référence du cross-check FPGA bit-exact [clip chemin=0, sat sortie=0] |
| `extrema_vol0.raw` | VOLUME=0 (silence) | modèle matériau-réaliste at2150_model.py (arith fpga, Fs=2 MHz) — référence du cross-check FPGA bit-exact [clip chemin=0, sat sortie=0] |
| `extrema_vol127.raw` | VOLUME=127 (gain ~x1,98) | modèle matériau-réaliste at2150_model.py (arith fpga, Fs=2 MHz) — référence du cross-check FPGA bit-exact [clip chemin=0, sat sortie=12692] |
| `modeswitch_lp_hp.raw` | Transition de MODE LP->HP à l'échantillon 833333 (mise à l'échelle de 20000 à 48 kHz), SANS reset des intégrateurs (spec 4.4) | modèle matériau-réaliste à états continus [clip chemin=0, sat sortie=0] |

## Empreintes SHA256 (référence figée)

Les fichiers `.raw` sont exclus du suivi git (`*.raw` dans `.gitignore`,
convention du repo) ; ils se régénèrent déterministement par la commande
ci-dessous. Les empreintes ci-après figent la référence : le cross-check
FPGA (jalon M3) doit produire des sorties identiques. Vérification SANS
régénérer : `python3 tools/gen_ref_vectors.py --check`.

| Fichier | SHA256 |
|---|---|
| `bypass_std.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_00.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_01.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_02.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_03.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_04.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `env_shape_05.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `env_shape_06.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `env_shape_07.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `env_shape_08.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_09.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_10.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_11.raw` | `f89516b7f2b372aa7439bb0b96fcee7a3f9fd070f7d3aa42c0d3daa43c8c9e83` |
| `env_shape_12.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `env_shape_13.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `env_shape_14.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `env_shape_15.raw` | `533f82857857384df31118ac5191858a6fa31416fcced57dfb1379d9ef35c462` |
| `extrema_cutoff0.raw` | `e478e29c3b8cbe0aedbeb775d060611472495cb9aef3398360a97f89dda3d220` |
| `extrema_cutoff127.raw` | `ff47a79e37f392e9016c922cd9dcf01377cc8fd8d3b76996a1d634ec744d577a` |
| `extrema_vol0.raw` | `78cd5bc7255f59e326075a648169076e962b9b39c0fd5f6d6462b62e41709662` |
| `extrema_vol127.raw` | `70d94200e3c28bdb630330a0b9110e67c4e783841c02e1eff4de221901d09575` |
| `hp_r0.raw` | `d33f76da1f6495094a23441cbc859a93b279c22e2b8b7d68a083d4b97b9800f1` |
| `hp_r1.raw` | `943551a165b4c888a095b62193637227e6bc02d09d5e16ef80f063b8a5037e41` |
| `hp_r2.raw` | `032ea992259ad93e0d34f99281c9f77ae292e07c2ce4e260609c515ac613c937` |
| `modeswitch_lp_hp.raw` | `3b11017a65d93c99ddad5cd374cb5a4577595b1f473bb9639f51c3e8bbb72bcc` |

## Reproductibilité

```
python3 tools/gen_ref_vectors.py                  # régénère et re-vérifie tout
python3 tools/gen_ref_vectors.py --check          # vérifie les SHA256 sans régénérer
python3 tools/gen_ref_vectors.py --verify-determinism  # régénère et compare les SHA256
```
