# Rapport de clôture formelle — jalons M1 et M2 (AT2150A spec rev 0.2)

Date : 21/12/2026. Périmètre : **aucun développement** — vérification des
critères d'acceptation des jalons M1/M2 (spec section 8) contre les preuves
existantes, suites ré-exécutées à l'appui. Références : `at2150a-spec.md`
rev 0.2, `AT2150-IMPL-NOTES.md`, `vectors/MANIFEST.md`.

État git au moment de la clôture : commit `dffff38` (passe de consolidation
M1/M2-bis, suite verte, MIDISYN.TOS inchangé, `hello.tos`/`initonly.tos`/
`wraptest.tos` versionnés).

## M1 — Interface AT2150A dans STonSynth : CLOS

Critère spec 8 : « registres ID, REV, CTRL, bypass, détection par cookie.
Valider les tests 7.2 associés. Aucun filtre DSP à ce stade. »

| Critère 7.2 | Preuve | Résultat ré-exécuté 21/12 |
|---|---|---|
| ID=$50 / REV=$01 (4.3), lecture seule | `tools/test_at2150_regs.py` | PASS (17/17 contrôles) |
| Reset 3.2 : CTRL=0, CUTOFF=80, RES=0, VOL=64, CLIP=0, intégrateurs vides | `tools/test_at2150_regs.py` | PASS |
| STATUS bit0 miroir EN (4.5) ; CLIP sticky auto-effacé à la lecture | `tools/test_at2150_regs.py`, `tools/test_at2150_q30.py` | PASS |
| Écritures >127 ignorées (CUTOFF/VOLUME), RES bits 7:4 ignorés | `tools/test_at2150_regs.py` | PASS |
| Détection cookie AT25 avec/sans extension, **sans écriture MMIO**, lectures → 0, pas de bus error non attrapé | `tools/test_wraptest.py` (present on/off, 0 ligne trace M, décisivité par mutation prouvée), `tools/test_midisyn.py` (YM seul : aucune écriture $FF8900), `tools/test_midisyn_hatari.py` (Hatari stock : 1 bus error attrapé + recovery) | PASS (tous) |
| Bypass bit-identique (3.3/7.1) | `bypass_std.raw` bit-identique au modèle indépendant `ym2149_ref.py` (0 LSB) ; plage bypass EN 0→1 bit-identique à l'entrée | PASS |
| Read-modify-write CTRL (4.11) : CC75/CC76 préservent l'autre champ | `tools/test_midisyn.py` (RMW CTRL mode/en) | PASS (41/41) |
| Non-régression programme historique | `tools/test_midisyn.py` 41/41, `tools/test_midisyn_hatari.py` 10/10 (Hatari stock, même binaire MIDISYN v8) | PASS |
| Alias YM 16–23 supprimés (C1) | `tools/test_midisyn.py` (« aucune écriture via sélecteur YM ≥ 16 »), `tools/test_wraptest.py` (sélecteur 16 → YM 0) | PASS |

## M2 — Modèle DSP de référence : CLOS

Critère spec 8 : « SVF TPT, arithmétique Q2.30, LUT de coefficients, modes
LP/BP/HP, tests de stabilité, golden vectors PCM. »

| Critère | Preuve | Résultat ré-exécuté 21/12 |
|---|---|---|
| Chemin filtre Q2.30 (5.6) conforme au modèle SVF TPT flottant indépendant (5.5) | `tools/test_at2150_q30.py` : hp_r0/r1/r2, lp, bp — écart mesuré **1 LSB** (seuil PASS 8 LSB) ; décisivité : variante « k saturé » (ancien Q1.23) diverge fortement | PASS |
| HP résonances 0/1/2 : k = 2,000 / 1,3636 / 1,0345 sans saturation (5.3) | vecteurs `hp_r0/raw`, `hp_r1.raw`, `hp_r2.raw` + tests ci-dessus | PASS |
| Modes LP/BP/HP | vecteurs + `test_at2150_q30.py` | PASS |
| Stabilité aux extrema : CUTOFF 0/127, VOLUME 0/127, saturation observée et CLIP positionné | `extrema_*.raw`, `test_at2150_q30.py` (extrema bp cutoff=42 res=15 vol=127) | PASS |
| 16 formes d'enveloppe (3.6) | `env_shape_00..15.raw` bit-identiques au modèle indépendant ; `tools/test_ym_baseline.py` **21/21** (divideurs tone/enveloppe/bruit) | PASS |
| Transitions : MODE sans reset d'intégrateurs (4.4) ; EN 0→1 avec reset (3.4) | `modeswitch_lp_hp.raw` (états continus à 1 LSB) ; `test_at2150_regs.py` (écart 1 LSB vs modèle ; variante sans reset : 1543 LSB — décisivité démontrée) | PASS |
| Vecteurs PCM golden (7.3) | `vectors/` : 25 vecteurs `.raw` + `MANIFEST.md` (références externes, pas de comparaison du code à lui-même) ; SHA256 figés | `gen_ref_vectors.py --check` : **25/25** |

## Écarts constatés

**Aucun écart** entre les critères d'acceptation M1/M2 et l'existant. Les
suites complètes ont été ré-exécutées le 21/12/2026 et sont toutes vertes :
`test_at2150_regs.py` 17/17, `test_wraptest.py` PASS, `test_ym_baseline.py`
21/21, `test_at2150_q30.py` PASS, `test_midisyn.py` 41/41,
`test_midisyn_hatari.py` 10/10, `gen_ref_vectors.py --check` 25/25.

Réserves (hors périmètre M1/M2, à traiter en M3) : la conformité CI-DESSUS
est démontrée **côté émulateur** ; le cross-check FPGA contre les vecteurs
golden (SHA256 du MANIFEST) et la qualification des multiplicateurs Q2.30
sont des livrables M3.2/M3.5, pas des critères M1/M2.

## Conclusion

M1 et M2 sont formellement clos. Base de départ pour M3 : commit `dffff38`
(+ présent rapport), tag `at2150a-0.2-conforme`.
