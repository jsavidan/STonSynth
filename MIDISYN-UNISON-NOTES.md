# MIDISYN — Unison & detune : notes de conception et décisions

Fichier de notes pour l'implémentation de l'unison + detune de pitch dans
midsyn (`build_midisyn.py` → `MIDISYN.TOS`). Toute décision non couverte par
le prompt de mission est documentée ici.

## 1. Mécanisme d'allocation existant (v5, documenté avant toute réécriture)

Le programme v5 est **strictement monophonique** :

- **Une seule voix** : le canal A du YM2149 (registres de période 0/1,
  volume 8). Les canaux B et C ne sont jamais utilisés (volumes 9/10 mis à 0
  à l'init, tons B/C désactivés dans le mixeur : `andi #$C0` / `ori #$3E`).
- **État de la note** : un seul octet, `d7.b` = note active (`$FF` = aucune).
- **Note On** (vélocité > 0, note dans 48..84) : écrit la période (table
  `period_table`, index = (note-48)*2) dans les registres 0/1, volume 15 en
  registre 8, mémorise la note dans `d7`. **Écrasé sans condition** : un
  nouveau Note On remplace la note en cours sur le canal A (vol de voix
  implicite, toujours le canal A).
- **Note Off** : ne libère (volume 8 ← 0) que si la note reçue est égale à
  `d7` ; sinon ignoré. Pas de table de notes : une note « volée » ne peut
  plus être libérée par son Note Off (comportement assumé de la v5).
- **Mixeur** : figé à l'init (ton A seul activé, bruits coupés). Jamais
  retouché ensuite ; le silence obtenu par volume = 0.
- **CC MIDI** : tous ignorés sur YM2149 seul (protège les registres, les
  selects ≥ 16 rebouclent) ; sur AT2150A, CC 7/71/74/75/76 pilotent le filtre.
- **Plage de notes** : 48..84 seulement (37 entrées de table).

Conséquence pour la mission : il n'existe **pas d'allocateur de voix** à
préserver — la « non-régression » signifie que le mode unison OFF (défaut,
CC102 jamais touché) doit reproduire à l'identique ce comportement mono
canal A.

## 2. Plan retenu (v6)

1. **Infrastructure de test hôte** (STonSynth) : commandes shell `midicc`
   (injection de Control Change) et `ymdump` (lecture des registres YM
   ombrés) + driver Python pilotant l'émulateur via stdin.
2. **Étape 1 — unison + duplication** : allocateur à table de notes unifié
   (3 voix YM, 4 slots de notes), CC102 on/off, duplication sur 2 voix, vol
   de voix, Note Off atomique. Le mode mono (unison off) garde le
   comportement v5 (voix = canal A forcé).
3. **Étape 2 — detune** : CC103, LUT de 128 facteurs en virgule fixe
   précalculés à la génération, multiplication entière `mulu.w` au Note On.
4. **Étape 3 — tests** : ceux de la mission + non-régression v5 + YM2149 seul.

### Structure de données (v6)

- `unison_on` (octet) : 0/1, posé par CC102 (<64 = off, ≥64 = on).
- `detune_cc` (octet) : valeur brute CC103 (0..127).
- Table de voix (3 entrées) : `voice_owner[v]` = slot de note propriétaire
  (`$FF` = libre). Le rôle (main/dup) est déduit de `note_main`/`note_dup`.
- Table de notes (4 slots) : `note_active`, `note_number`, `note_main`
  (index de voix, `$FF` = aucune), `note_dup`, `note_age` (mot).
- `age_ctr` (mot) : compteur d'âge incrémenté à chaque Note On.
- 4 slots suffisent : une note active possède toujours ≥ 1 voix (sinon elle
  est tuée immédiatement), donc ≤ 3 notes actives + 1 en cours d'allocation.

### Stratégie de vol de voix (interprétation documentée)

Le prompt demande à la fois « voler la voix la plus anciennement déclenchée »
et « une note peut perdre sa voix dupliquée avant de perdre sa voix
principale ». Ces deux phrases ne sont compatibles que si **l'âge est celui
de la note** (les deux voix d'une note partagent l'instant de déclenchement
de la note). Politique retenue :

- À chaque Note On, la note reçoit un âge croissant (`age_ctr`).
- Quand une voix est nécessaire et qu'aucunes n'est libre : on choisit la
  **note active la plus ancienne** (hors note en cours d'allocation) et on
  lui prend **sa voix dupliquée si elle en a une, sinon sa voix principale**.
- Si une note perd sa voix **principale** alors qu'elle a encore sa voix
  dupliquée, la dupliquée est **promue** principale (la note continue de
  sonner, légèrement désaccordée) ; la note ne meurt que quand elle perd sa
  **dernière** voix. Jamais de voix orpheline.
- En mode mono (unison off), le Note On prend **toujours le canal A** (comportement
  v5) : si le canal A appartient à une note de la table, celle-ci subit les
  règles ci-dessus (perte de dup, promotion, ou mort).

### détune

- `periode_voix2 = periode_voix1 × 2^(cents/1200)`, cents = CC103 × 50/127
  (0..50 cents). Facteur ≥ 1 → période plus longue → voix dupliquée **plus
  grave** (bémol) de 0 à 50 cents. C'est la formule du prompt, appliquée
  telle quelle.
- LUT de 128 facteurs en **Q15** (facteur × 32768, tient dans un mot non
  signé : max ≈ 33728) précalculée en Python à la génération :
  `facteur_q[v] = round(32768 × 2^((v×50/127)/1200))`. `v=0` → 32768
  exactement → unisson parfait **exact** (registres identiques).
- Au Note On : `p2 = (p × facteur_q + 16384) >> 15` (mulu.w 16×16→32 bits,
  arrondi au plus proche). Aucun float, aucune division dans le chemin audio.
- **Décision** : un changement de CC103 en cours de note ne s'applique qu'aux
  **nouvelles** notes (choix autorisé par le prompt, le plus simple et le
  plus déterministe).
- **Tolérance de quantification** : la période YM est un entier 12 bits ;
  l'erreur d'arrondi vaut au plus 1/2 LSB de période, soit en cents
  ≈ 1200·log2(1 + 0,5/période) : ~7 cents en note 84 (période ≈ 119),
  < 1 cent en note 48 (période ≈ 956). Inévitable sur le matériel réel.

### Autres décisions

- **Bascule unison on/off en cours de note** : aucun registre n'est réécrit
  au moment du CC102 ; les notes tenues gardent leurs voix, seules les
  suivantes suivent le nouveau mode (exigence du prompt, satisfaite par
  construction puisque toutes les notes vivent dans la même table).
- **Spread d'enveloppe optionnel (CC dédié)** : **non implémenté** en v6.
  Il demanderait de programmer le générateur d'enveloppe matériel (registres
  11-13 + bit 4 des volumes) et de compliquer les tests déterministes de
  registres ; à réévaluer plus tard.
- **Compteur d'âge 16 bits** : après 65535 Note On sans reset, l'ordre des
  âges déborde et le vol de voix peut choisir une voix « fausse » (glitch
  musical, pas de crash ni de note bloquée). Limitation documentée, non
  corrigée (renormalisation trop coûteuse en assembleur main-encodé).
- **Retrigger** (Note On sur une note déjà active) : l'ancienne entrée est
  tuée (voix libérées) puis réallouée — évite les doublons de numéro de note
  dans la table et les voix orphelines au Note Off.
- **Note Off d'une note inconnue** (jamais jouée, ou déjà volée/tuée) :
  ignoré, sans écho console — identique à la sémantique v5.
- **Écho console** : inchangé ('N' au Note On accepté, '-' au Note Off qui
  libère effectivement quelque chose).
- **Mixeur** : à l'init, tons A+B+C activés (`ori #$38` au lieu de `#$3E`),
  bruits toujours coupés ; plus jamais retouché ensuite — le silence se fait
  par volume = 0 comme en v5. En mode mono pur, les volumes B/C restent à 0 :
  comportement audible identique à v5.
- **CC102/103 Fonctionnent sur YM2149 seul comme sur AT2150A** (pur software,
  aucun registre d'extension touché) ; les CC AT2150 (7/71/74/75/76) restent
  ignorés sur YM2149 seul, comme en v5. Tout autre CC est ignoré sans effet
  de bord.

---

## Journal de debugging v6 (session du 2025-06) — bugs trouvés et corrigés

Quatre bugs réels ont été trouvés par les tests sur émulateur (driver
`tools/stonsynth_drive.py` : injection MIDI par FIFO + trace de chaque
écriture $FF8802). Ils sont documentés ici car ils piègent tout code
68000 main-encodé ;

### Bug 1 — index `.w` alimentés par des `move.b` (bits 8-15 périmés)

`move.b` ne charge que l'octet bas d'un registre data : les bits 8-31
restent **périmés** (comportement réel du 68000, fidèlement émulé).
Tout registre chargé par `move.b` puis utilisé comme index `(a0,dN.w)`
doit être nettoyé par `and.w #$FF,dN`, sinon l'index vaut
`stale<<8 | valeur` (constaté : d1.w = 0x0100 au lieu de 0x0000, tous
les accès tombant 256 octets trop loin).
**Correctif** : `and.w #$FF` systématique dans `detach_voice` (d7, d1),
`claim_voice` (d7, d3) et `release_voice` (d0) après chaque charge
d'octet destinée à servir d'index.

### Bug 2 — comparaison d'âge SIGNÉE (BGE) dans `steal_voice`

`cmp.w d1,d3` + `BGE` avec « meilleur âge » initialisé à $FFFF :
en signé $FFFF = -1, donc **tout candidat était sauté** (age ≥ -1
toujours vrai) → chemin défensif → vol sur un slot mort → voix $FF →
écritures YM sur les sélecteurs -2/-1 puis **7 (le mixeur !)**.
**Correctif** : branche **BHS** (non signée), cohérente avec un
compteur d'âge 16 bits qui déborde.

### Bug 3 — flag chip (YM2149/AT2150A) porté par d3, clobberé par l'allocateur

La convention « d3-d6 préservés » était violée : `claim_voice` et
`steal_voice` utilisent d3 comme scratch. Après un Note On, un CC
filtre AT2150 testait un d3 périmé → écritures sur les registres
d'extension **même sur un YM2149 seul** (où le sélecteur 19 boucle sur
le registre YM 3 !).
**Correctif** : le flag chip vit en mémoire (`chip_flag`, lu par
`move_b_pcrel` dans le handler CC, dans d1 pour préserver d0 = valeur
du CC). La convention est maintenant « d4-d6 préservés (parser MIDI) ».

### Bug 4 (harnais de test, pas MIDISYN) — overrun de l'ACIA émulée

L'ACIA 6850 émulée n'a qu'**un** registre de réception (rdr) : si le
CPU ne lit pas assez vite (écho console GEMDOS pendant le traitement
d'un message), l'octet suivant l'écrase. Le vrai 6850 a un buffer de
2 octets. Le driver pace donc les octets MIDI (4 ms/ octet, bien plus
lent que le MIDI réel à 320 µs/octet). À noter pour le matériel réel :
l'écho console à chaque Note On peut faire déborder un vrai 6850 si le
GEMDOS met plus de ~640 µs à rendre la main — comportement v5 inchangé,
à surveiller.

## Implémentation du detune (étape 2)

- `detune_lut` : 128 mots Q15 émis par le générateur,
  `facteur[v] = round(32768 × 2^((v×50/127)/1200))` ; v=0 → 32768
  exactement (unisson parfait exact), v=127 → 50 cents.
- Dans `claim_voice`, chemin `cv_period` : si rôle = dup (d2 ≠ 0),
  `p2 = (p × facteur[detune_cc] + 16384) >> 15` — `mulu.w` (16×16→32
  bits) + `addi.l #16384` + deux `lsr.l` (#8 puis #7, le champ de
  compte immédiat ne codant que 1..8). Aucun float, aucune division,
  aucune trigonométrie au Note On.
- Cents positifs = dup plus **grave** (période plus longue).
- Appliqué aux **nouvelles** notes uniquement (CC103 mid-note sans
  effet sur les notes tenues — choix documenté).
- La voix volée puis réclamée reçoit la période **detunée de la
  nouvelle** note (vérifié par test : 319 → 328 à 50 cents).

## Suite de tests

`tools/test_midisyn.py` (39 checks, 3 runs consécutifs stables) :
non-régression mono v5, unisson parfait à CC103=0 sur 48/60/84,
constance du detune à 50 cents (tolérance de quantification
documentée), contre-exemple offset absolu (25/50/193 cents),
vol de voix (dup d'abord, main ensuite, promotion, mort à la dernière
voix), Note Off atomique, switch de mode mid-note dans les deux sens,
CC103 mid-note, CC ignorés, hors-gamme, retrigger, cœur YM2149 seul
(résultats identiques + CC filtre ignorés après des notes), AT2150A
présent (CC filtre v5 fonctionnels).

---

## Session Hatari (2025-12) — image disquette MIDISYN.ST et bugs réels trouvés

### Livrable : `MIDISYN.ST` (racine du repo)

Image disquette 720 Ko FAT12 bootable, construite par
`tools/make_midisyn_disk.py` (mtools + suppression des entrées VFAT) :

- `MIDISYN.TOS` à la racine (lancement manuel depuis le desktop) ;
- `AUTO/MIDISYN.PRG` (auto-démarrage) — **EmuTOS n'exécute que les
  `*.PRG` du dossier AUTO** (prouvé par trace `Fsfirst("\AUTO\*.PRG")`) ;
  le TOS réel accepte .PRG/.TOS/.TTP, donc .PRG marche partout ;
- `LISEZMOI.TXT` (aide-mémoire des CC, CRLF).

Vérifié sous Hatari 2.5.0 headless + EmuTOS 1.4 192K (`--machine st`) :
10/10 checks end-to-end PASS (auto-boot Pexec, Super(0), sentinelle
d'init, Note On/Off mono, unison parfait CC102, Note Off atomique,
detune 50 cents CC103 → périodes 426/438 sur note 62, 0 bus error).
Suite STonSynth `tools/test_midisyn.py` : 39/39 PASS (non-régression).

### Bug 5 — adresses matérielles émises en `$FFFFxxxx`

Hatari ne miroite pas `$FFFF8800` dans sa memory map (contrairement à
ce que laissait croire STonSynth, mémoire plate masquée). Toutes les
adresses IO passent en **`$00FFxxxx`** (20 occurrences dans
`build_midisyn.py`) : identique sur un vrai 68000 (bus 24 bits,
troncature d'adresse), fonctionne sur STonSynth et Hatari.

### Bug 6 — helper console : fonction GEMDOS 5 = Cprnout, pas Cconout

Le helper `cconout` utilisait le trap #1 fonction **5** (Cprnout =
imprimante) au lieu de **2** (Cconout). Sans imprimante, EmuTOS boucle
indéfiniment en interrogeant le port A du YM → programme figé.
Corrigé dans `build_midisyn.py` ; **le même bug existait dans le
dispatch natif de STonSynth** (`machine/gemdos.c` : `case 5: Cconout`)
→ ajout de `case 2: Cconout`, `case 5` conservé en alias legacy
documenté, et `case 32` (Super) en no-op silencieux.

### Bug 7 — `Super(0)` obligatoire au démarrage

Sous un vrai GEMDOS (EmuTOS/Hatari, et sur ST réel), les écritures en
`$FF8xxx` depuis le **mode utilisateur** provoquent un **bus error**
(prouvé par programmes YMTEST contrôlés : sans Super → bus error à la
première écriture ; avec Super(0) → 0 erreur, les 3 encodages
d'adressage passent). Le commentaire v3 « PSG/ACIA non protégés en
mode utilisateur » était faux (jamais testé sous vrai GEMDOS ;
STonSynth n'émule pas les privilèges). Correctif : `Super(0)` émis au
label `start` (`clr.l -(sp)` ; `move.w #$20,-(sp)` ; `trap #1` ;
`addq.l #6,sp`). MIDISYN ne rend jamais la main à l'OS, pas de
restauration nécessaire.

### Recette de test Hatari headless (reproductible)

- EmuTOS 1.4 192K (`etos192uk.img`, rapporte TOS 1.04) avec
  `--machine st` — le TOS 1 Mo bundlé avec Hatari (v2.06) pose des
  problèmes de MMU/protection ;
- `HOME=<répertoire vide>` pour isoler de la config utilisateur
  (~/.hatari.cfg peut insérer d'autres disques / GEMDOS HD) ;
- `SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy` ;
- **les deux flags `--midi-in` ET `--midi-out` sont requis** : le
  midi-out par défaut compilé (`/dev/snd/midiC1D0`) n'existe pas sur
  macOS et son échec d'open désactive TOUT le MIDI ;
- ouvrir le FIFO MIDI en `O_RDWR|O_NONBLOCK` **avant** de lancer
  Hatari (sinon son `fopen("rb")` échoue) ;
- `--trace psg_write,gemdos` : lignes `ym write data reg=0x.. val=0x..`
  et `GEMDOS 0x.. Nom(...)` ; filtrer `reg=0xe` (port A, pollué par le
  driver disquette d'EmuTOS).

### Piège mtools sur macOS (tools/make_midisyn_disk.py)

mtools 4.0.41 échoue (« no match for target » sur mcopy, entrées de
répertoire manquantes sur mmd) quand il hérite de **`LC_CTYPE=UTF-8`**,
valeur exportée par défaut par macOS qui **n'est pas un nom de locale
valide** → `setlocale()` échoue et la conversion de noms de fichiers
déraille. Bash masque le problème car il réécrit `LC_CTYPE=C.UTF-8`
pour ses propres enfants. Correctif dans le script : **`LC_ALL=C`**
forcé dans l'env des subprocess mtools (domine LANG/LC_CTYPE).

### Flake observé sur la suite STonSynth (non résolu, documenté)

Une mort sporadique de l'émulateur STonSynth a été observée une fois
(BrokenPipe sur le FIFO MIDI au démarrage du test AT2150, ~1 run sur
10 ; 0/30 en reproduction ciblée spawn→note→close ; 9/10 runs de suite
à 39/39). Aucun mécanisme reliant les correctifs Hatari (Super no-op,
Cconout fn 2, adresses $00FFxxxx) à une mort de processus n'a été
trouvé — le `default` d'avant était comportementalement équivalent et
Cconout ne fait qu'écrire sur stderr. Piste privilégiée : une course
préexistante dans le thread lecteur du FIFO MIDI de l'émulateur
(l'ACIA émulée est déjà connue pour ses overruns, cf. bug 4). À
investiguer si le flake se reproduit plus souvent.
