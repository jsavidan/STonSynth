# AT2150A — Notes d'implémentation STonSynth

Révision spec : **0.2** (validée par le propriétaire le 20/12/2026).
Les sections rev 0.1 (arithmétique Q1.23, interface à sélecteurs YM 18–22,
« tests unitaires C » disparus) ont été retirées le 21/12/2026 lors de la
passe de consolidation M1/M2-bis ; elles subsistent dans l'historique git.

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
  **Rendu reproductible en M1/M2-bis** : générateur versionné dans
  `build_tos_tests.py` + test automatisé `tools/test_wraptest.py`
  (décisivité vérifiée par mutation temporaire du décodage 4 bits).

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

---

# Passe de consolidation M1/M2-bis (21/12/2026)

Comble les écarts de couverture de tests constatés lors de la clôture
formelle M1/M2, sans changement de comportement de l'émulateur :

- **Tests automatisés ajoutés** — `tools/test_at2150_regs.py` (17 contrôles) :
  relecture des valeurs de reset (spec 3.2 : CTRL=0, CUTOFF=80, RES=0,
  VOL=64, CLIP=0), ID=$50/REV=$01, STATUS bit0 = miroir de CTRL.EN (4.5)
  sur bascules EN, écritures 128..255 ignorées sur CUTOFF/VOLUME (5.2/4.10,
  valeur précédente conservée), ID/REV en lecture seule, et transition
  EN 0→1 avec reset des intégrateurs (3.4) vérifiée en PCM contre le modèle
  SVF flottant indépendant (écart mesuré 1 LSB ; variante sans reset :
  1543 LSB — décisivité démontrée).
- **Infrastructure de test côté émulateur** (aucun changement de comportement) :
  commande shell `at2150 poke <offset> <val>` (écriture brute via
  `at2150_write_w` sans clamp — les commandes `cutoff`/`vol` clampent leur
  argument) et capture `at2150 capenswitch` → `at2150_capture_enswitch_raw`
  (`machine/audio.c`, `include/at2150.h`, `shell/ui.c`) ; `render_std_program`
  étendu aux événements EN (vecteurs golden C5 vérifiés byte-identiques
  avant/après par SHA256).
- **wraptest versionné** : `build_tos_tests.py` émet `wraptest.tos` ;
  `tools/test_wraptest.py` l'exécute sous EmuTOS present on/off — PASS dans
  les deux cas (code résultat dans le registre YM 14, la console GEMDOS
  n'atteignant pas le PTY en headless), traces YM identiques, aucune
  écriture MMIO $FF8900. Décisivité vérifiée par mutation temporaire
  (décodage 5 bits → échec code 0xF1).
- **MANIFEST figé** : `tools/gen_ref_vectors.py` distingue le seuil PASS du
  test (8 LSB) de l'écart mesuré (1 LSB, tableau), ajoute les empreintes
  SHA256 des 25 vecteurs `.raw` (les `.raw` restent hors git — `*.raw` dans
  `.gitignore` — les SHA256 figent la référence pour le cross-check FPGA en
  M3), et son template est déterministe (2 régénérations byte-identiques) ;
  nouveau mode `--check` (vérification sans régénérer).

---

# Addendum spec 0.3 / jalon M3 (21/12/2026, arbitrages propriétaire)

- **Cadence FPGA figée à 2 MHz natif** (qualifiée par inspection HDL :
  `audio.v` `.CLK(clk_2)`, `YM2149_volmix.vhd` `p_op_mixer` à chaque front
  montant) ; LUT recalculée à Fs = 2 MHz. L'émulateur reste à 48 kHz.
- **Erratum 4.1** : fenêtre AT2150 décodée uniquement en mode ST (!ste) sur le
  core MiST, gated sur `ste_dma_snd_sel` ; mode STE 100 % historique.
- **LUT partielle matériau-réaliste figée** : a1 delta 27 bits + g(c) 128×26
  bits + k 16×33 bits = 59 152 bits ≈ 8 M9K ; a2 = (g·a1)>>30 puis
  a3 = (g·a2)>>30 (produits chaînés, troncature vers zéro, clamp sans CLIP).
  Motivation : préserver les M9K pour la révision B (drive AT2151A).
- **Modèle de référence** `tools/at2150_model.py` : double arithmétique
  ('emulator' = miroir bit-exact de machine/audio.c, validé 0 LSB vs captures
  48 kHz ; 'fpga' = matériau-réaliste). Largeurs vérifiées à la construction.
- **Vecteurs au domaine FPGA 2 MHz** : 25 vecteurs régénérés depuis le modèle
  (Fs = 2 MHz, int16 LE, 2 260 000 échantillons uniformes, x = ym16<<14,
  sortie y>>14 saturée) ; déterminisme prouvé (2 générations, SHA256
  identiques) ; `--check` 25/25. Ancien set 48 kHz figé dans
  `vectors-48k-archive/` (preuve C5/C6 dans l'historique git). Écart émulateur
  assumé et documenté (≤ 1 LSB int16, `--gap48k`) ; suites existantes vertes
  (21/21, Q30, regs 17/17, wraptest, 41/41, 10/10).
- Spec `at2150a-spec.md` amendée en **rev 0.3** (historique, 4.1, 5.1, 5.4,
  6.2, 7.3, 9).
