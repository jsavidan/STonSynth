# MIDISYN — notes de diagnostic et écarts

## Cause racine du plantage « Address error addr=00010101 → Double bus error »

`loadprg` démarre le programme 68K **sans qu'aucun TOS n'ait été exécuté** :
`init_mem()` fait un `memset(mem, 0, MEMSIZE)` et `cpu_reset()` ne restaure que
les vecteurs 0 (SSP) et 4 (PC de reset). Tous les autres vecteurs d'exception
(bus error $08, address error $0C, illegal $10, trap #1 $84, ...) valent **0**.

Tout `trap #1` (GEMDOS) du programme — `Super(0)` dans la v2, `Cconws` dans la
v4 — suivaient le chemin : `ex_trap()` → `gemdos_first_time()` (retour immédiat
car `nocart=1`) → vecteur $84 = 0 → `exception()` → **pc=0** → exécution de
garbage en mémoire basse → erreurs à adresses impaires (dont $10101, dans la
zone du programme) → vecteur $0C = 0 → pc=0 → ... cascade qui vide la pile de
$8000 vers ~$900 par empilements successifs, jusqu'au « Double bus error ».

C'est pourquoi le même motif existait avant/après la suppression de `Super(0)` :
les deux versions appelaient `trap #1`. La v3 sur disque (sans aucun appel OS)
tournait « silencieusement » sans planter — mais sans message d'accueil non plus.

Reproduction minimale : `hello.tos` (généré par `build_tos_tests.py`) qui ne
fait qu'un `Cconws` — reproduisait à l'identique `addr=00010101`, `sp~$0800`,
`sr=2700`, « Double bus error ».

## Corrections côté hôte (STonSynth)

1. **Dispatch GEMDOS natif direct** (`stonxcpu/cpubis.c`, `machine/gemdos.c`) :
   quand le vecteur trap #1 est nul (pas de TOS, pas de cartouche), `ex_trap`
   émule la trame d'exception, appelle `gemdos_dispatch()` puis émule le RTE.
   Les programmes « nus » peuvent utiliser les services console GEMDOS.
2. **Cconws (9) fonctionnel** : la porte `redirect_cconws` (jamais mise à 1)
   est supprimée ; sortie via `ec_stderr` (terminal message + fichier de log).
3. **Cconout (5) ajouté** (écho console caractère par caractère).
4. **Diagnostic vecteur nul** (`exception()`, `execute()` cas bus/address error) :
   au lieu de sauter à pc=0 et cascader, le CPU s'arrête avec un message clair
   (« Exception N at pc=... with NULL vector: no TOS/handler installed »).
5. **init_midi() au démarrage** (`main.c`) + hook ACIA inconditionnel
   (`acias_init`) : la variable C `midi` était morte (`set midi 1` ne liait
   rien, `declare_int_var` n'étant jamais appelé) ; l'init ne se faisait que
   paresseusement depuis `midi_push_byte`. Supprimée.
6. **Chemin direct YM supprimé** : `machine/midi_coremidi.c` et
   `include/at2150_midi.h` supprimés (ils écrivaient les registres YM en C,
   court-circuitant le 68K et l'ACIA). La commande shell `midi` ne garde que
   `midi list` (sources auto-connectées par `init_midi`).
7. **Bug « go » après « loadprg »** (`boss.c`) : le flag `boss_first_time`
   statique de `boss_cmd_go` n'était pas partagé avec `loadprg` ; un `go`
   tapé après `loadprg` réinitialisait toute la machine (`init_mem` efface la
   RAM → programme perdu, reboot TOS). Flag `boss_initialized` partagé.
8. **AT2150 câblé sur le bus 68K** (`machine/audio.c`) : les valeurs de select
   16..23 sur $FF8800 accèdent aux registres AT2150 (ID, REV, CTRL, CUTOFF,
   RES, STATUS) via $FF8802. `at2150 present on|off` (défaut on) simule un
   YM2149 seul (selects ≥ 16 rebouclent sur 4 bits, comme le vrai YM2149).
9. **`fflush` du fichier de log** (`emulc/ec_util.c`) pour survivre aux kills.
10. `DEBUG_GEMDOS` passé à 0 (bruit de debug).

## Correctif « at2150 on → silence » (défaut de cutoff)

Symptôme : `at2150 on lp` rendait le son inaudible. Cause : `at2150_reset()`
mettait cutoff=0, or le mapping est fc = 40·300^(c/255) → cutoff 0 = **40 Hz** ;
un passe-bas à 40 Hz atténue le contenu AC de -30 à -40 dB et ne laisse que de
la DC (bloquée par la chaîne audio) → silence perçu.

Correctifs :
- `AT2150_DEFAULT_CUTOFF = 160` (≈ 1,4 kHz) dans at2150.h, appliqué par
  `at2150_reset()` — audible dans les 3 modes (mesures AC via dump PCM live,
  signal carré tenue + ymtest) : LP -0,4 dB, HP -12 dB, BP -15 dB vs bypass,
  contre -11…-41 dB à cutoff 0 selon le signal.
- Le programme 68K, à la détection AT2150, **lit CUTOFF et ne le réécrit à 160
  que s'il vaut 0** (défaut hardware nu = 40 Hz inaudible) — toute valeur
  utilisateur (shell ou CC avant loadprg) est préservée. CTRL/EN n'est pas
  touché. Vérifié par DBG : cutoff 0 forcé → écriture 160 ; cutoff 180 forcé →
  aucune réécriture.
- Shell `at2150 on` affiche l'état effectif (mode/cutoff/res) et avertit si
  cutoff=0 ; nouvelle commande `at2150 pcm <fichier|off>` qui dumpe le PCM
  live post-filtre (int16) pour vérifier « ce qu'on entend » sans oreilles.

## Programme 68K (`build_midisyn.py`, v5)

- Message d'accueil via GEMDOS `Cconws` (trap #1), chaînes en PC-relatif
  (`lea label(pc),a0`), alignées sur des adresses paires.
- **Détection YM2149 / AT2150A** : sentinelle $A5 écrite dans le registre YM 0,
  select 16 puis lecture de $FF8800 → $A5 sur YM2149 (rebouclage 4 bits),
  $50 (ID AT2150) sur AT2150A. Résultat affiché via `Cconws`, flag en d3.
- Écho console `Cconout` : 'N' sur Note On, '-' sur Note Off.
- **CC MIDI (0xB0) pour le filtre AT2150A** (v5) — ignorés si pas d'AT2150
  détecté (d3=0) pour ne pas corrompre les registres YM (selects ≥16 rebouclent) :

  | CC | Nom standard | Paramètre AT2150 | Échelle |
  |----|--------------|------------------|---------|
  | 74 | Brightness (cutoff) | CUTOFF (select 19) | 0-127 → 0-254 (×2) |
  | 71 | Resonance | RESONANCE (select 20) | 0-127 → 0-15 (>>3) |
  | 75 | Sound Controller #6 | MODE (CTRL bits 1-2, select 18) | <43=LP, 43-84=BP, ≥85=HP |
  | 76 | Sound Controller #7 | EN (CTRL bit 0, select 18) | <64=bypass, ≥64=enable |

  MODE et EN font un read-modify-write de CTRL (préserve l'autre champ).
  Tous les canaux MIDI sont acceptés (comparaison sur status & $F0).
  Vérifié : écritures exactes (enable→CTRL=1, cutoff 100→200, reso 64→8,
  HP→CTRL=5, LP→CTRL=1, bypass→CTRL=0) et zéro écriture parasite en mode YM.
- Corrections v3 conservées (pas de Super(0), condition 1er/2e octet MIDI,
  `andi.w #$ff,d0` avant l'index de la table des périodes).

Tests pas-à-pas : `build_tos_tests.py` génère `hello.tos` (Cconws+Cconout)
et `initonly.tos` (init ACIA/YM seule) avant le programme complet.

## Écarts STonSynth vs vrai TOS / MiST

1. **Pas de TOS exécuté** avec `loadprg` : pas de basepage, pas de vecteurs,
   pas de GEMDOS disque. Seuls Cconws/Cconout (et les fonctions déjà
   implémentées de `gemdos_dispatch`) répondent, via le dispatch natif direct.
   Sur un vrai TOS, le programme devrait être lancé par le shell TOS.
2. **Mode superviseur** : `loadprg` démarre le programme avec `sr=0x2700`
   (superviseur, IPL 7) et `sp=$8000`. Un vrai TOS lance les .TOS en mode
   utilisateur. Le polling pur fonctionne dans les deux modes (PSG/ACIA non
   protégés sur 68000), mais les interruptions sont masquées (IPL 7).
3. **Chargement à adresse fixe $10000** sous STonSynth sans table de relocation ;
   le binaire est 100 % PC-relatif. Pour un vrai TOS/Hatari/MiST, l'en-tête
   utilise désormais **ABSFLAG=0 + table de relocation VIDE** (un long à 0) :
   c'est la forme la plus portable (certains TOS gèrent mal ABSFLAG=1) et elle
   est sans effet sous STonSynth (loadprg ne lit que text+data).
4. **Réception ACIA avant l'init du programme** : les octets MIDI arrivés
   entre le reset machine et le master reset du programme sont perdus
   (le master reset 6850 efface RDRF) — comportement authentique du 6850,
   mais à connaître pour les tests (injecter les notes APRÈS le démarrage).
5. **Horloge ACIA** : l'émulateur simule la réception par alarmes en temps
   émulé ; le programme en polling pur n'a pas besoin des interruptions.
6. **YM2149 en lecture** : `LOAD_B_ff8800` renvoie les registres ombrés ;
   le select ≥ 16 reboucle sur 4 bits (fidèle au YM2149 réel).
7. **AT2150** : modèle logicielle dans STonSynth (filtre SVF dans le callback
   audio SDL2) ; sur MiST ce serait du matériel FPGA. La détection par ID
   ($50 au select 16) est designed pour marcher sur les deux.
8. **Son SDL2** : non vérifiable auditivement dans un environnement headless ;
   les écritures de registres YM ont été vérifiées (période 478 = do central
   pour la note 60, volume 15/0, mixer 0xFE).
9. **Timestamps CoreMIDI** : pour émettre depuis une source virtuelle de test,
   il faut l'API legacy `MIDIReceived` + `MIDIPacketList` avec un vrai
   timestamp (`AudioGetCurrentHostTime`) — `MIDIReceivedEventList` ne livre
   pas aux ports legacy dans nos tests.
