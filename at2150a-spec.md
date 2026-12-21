# AT2150A — Atari-compatible Programmable Sound Generator with Shared Resonant Filter

Révision : **0.2**
Date : 20 décembre 2026
Statut : proposition normative pour prototype — **valeurs figées par le propriétaire** à l'issue de la revue de conformité du 20/12/2026 (verdict rev 0.1 : non conforme)
Plateforme de développement : STonSynth
Plateforme matérielle cible : FPGA MiST, cœur Atari ST classique
Architecture : Motorola 68000 + YM2149 + filtre numérique résonant partagé

## Historique des révisions

- **0.1** (18/12/2026) : première proposition normative. Revue de conformité du 20/12/2026 : verdict **non conforme** (alias des sélecteurs YM 16–23, arithmétique Q1.23 saturée, divideurs YM2149 faux, formes d'enveloppe 0x4–0x7 incorrectes).
- **0.2** (20/12/2026) : intégration des arbitrages du propriétaire (non négociables) et des valeurs figées :
  1. **Interface MMIO indépendante uniquement** : suppression de tout alias des sélecteurs YM 16–23 sur $FF8800/$FF8802 ; accès AT2150 exclusivement via la fenêtre MMIO indépendante (décision 1, sections 3.1, 4.1, 4.2).
  2. **Adresse de base figée** : $FF8900 (section 4.1).
  3. **Détection par cookie matériel AT25** : registre COOKIE en lecture seule à base+$10..$13 ; remplace le mécanisme cookie-jar RAM / TSR de la rev 0.1 (section 4.9 réécrite).
  4. **STATUS figé** : bit0 = EN, bit1 = CLIP sticky auto-effacé à la lecture (section 4.5).
  5. **Reset figé** : CTRL=0, CUTOFF=80, RESONANCE=0, VOLUME=64, intégrateurs vides, CLIP=0 ; macros `AT2150_DEFAULT_*` (section 3.2).
  6. **Arithmétique figée Q2.30 signé** (plage ±3,9999998), multiplications 64 bits, décalage 30, troncature vers zéro, saturations ; remplace le Q1.23 (section 5.6 réécrite, décision 2).
  7. **Baseline YM2149 normative** ajoutée : divideurs tone/enveloppe/bruit et les 16 formes d'enveloppe selon le manuel Yamaha (nouvelle section 3.6).
  8. **Conversion d'entrée documentée** au regard de 5.1/5.7, sans modification du bypass (section 5.7).
  9. **Contrat du programme 68000** figé : détection au boot obligatoire, écritures MMIO directes, read-modify-write sur CTRL (nouvelle section 4.11).

L'intégralité de la rev 0.1 est conservée dans l'historique git du présent fichier.

- **0.3** (21/12/2026) : intégration des arbitrages propriétaire du 21/12/2026
  (jalon M3, intégration FPGA) :
  1. **Cadence FPGA figée à 2 MHz natif** (section 5.1 amendée) : le chemin
     audio YM du core MiST produit un nouvel échantillon mix à 2 MHz
     (qualifié par inspection HDL) ; le filtre SVF TPT y tourne à cette
     cadence, LUT recalculée à Fs = 2 MHz (formules 5.5 et mapping fc(c)
     inchangés). L'émulateur reste à 48 kHz (plateforme de développement).
  2. **Erratum 4.1 — décodage de la fenêtre en mode ST uniquement** : sur le
     core MiST, la plage $FF8900–$FF893F est le son DMA STE historique en mode
     STE ; la fenêtre AT2150A n'y est décodée qu'en mode ST (!ste), gated sur
     le signal `ste_dma_snd_sel` effectivement consommé par `ste_dma_snd.v`.
     Le mode STE reste 100 % historique (section 4.1 amendée, 6.2).
  3. **LUT partielle matériau-réaliste figée** (section 5.4 amendée) : a1
     stocké en delta (2^30 − a1) sur 27 bits, g(c) sur 128×26 bits, k(r) sur
     16×33 bits — total 59 152 bits ≈ 8 M9K ; a2 = (g·a1)>>30 puis
     a3 = (g·a2)>>30, produits chaînés dans cet ordre (troncature vers zéro
     à chaque étape). Le modèle de référence Python
     (`tools/at2150_model.py`, arithmétique 'fpga') réplique exactement cette
     arithmétique : le cross-check FPGA est bit-exact, sans tolérance.
     Motivation : préserver les M9K pour la révision B (drive AT2151A,
     LUT de courbe estimée 12–13 M9K ; 8 + 13 = 21/22 passe).
  4. **Vecteurs de référence au domaine FPGA 2 MHz** (section 7.3 amendée) :
     les 25 golden vectors sont régénérés depuis le modèle matériau-réaliste
     à Fs = 2 MHz (format .raw int16 LE inchangé, longueur uniforme
     2 260 000 échantillons) ; l'ancien set 48 kHz est figé en archive
     (`vectors-48k-archive/`, preuve C5/C6 dans l'historique git). L'écart de
     l'émulateur (inchangé, LUT complète 48 kHz) avec le set 2 MHz est assumé
     et documenté (≤ 1 LSB int16 mesuré à 48 kHz) ; sa conformité est portée
     par les suites existantes, indépendantes de `vectors/`.

---

## 1. Résumé et invariants

L'AT2150A est constitué de :

- Un générateur sonore YM2149 conservant son comportement historique (baseline normative en section 3.6).
- Un filtre numérique résonant commun aux trois canaux.
- Une **interface de registres indépendante** (fenêtre MMIO en $FF8900) pour contrôler le filtre.
- Un bypass matériel garantissant la rétrocompatibilité.
- Un **cookie matériel AT25** permettant une détection logicielle non destructive.

Le Motorola 68000 doit continuer à exécuter les logiciels Atari ST existants sans recompilation. L'extension est désactivée après chaque reset.

### 1.0 Exigences impératives

Ces exigences priment sur toute optimisation matérielle ou logicielle.

### 1.1 Fonctions incluses (révision A)

- PSG historique à trois canaux.
- Générateur de bruit partagé du YM2149.
- Enveloppe matérielle historique du YM2149 (16 formes, section 3.6).
- Mixage mono historique.
- Filtre résonant partagé.
- Trois modes de filtrage : Low-pass (LP), Band-pass (BP), High-pass (HP).
- Bypass matériel bit-identique.
- Contrôle de la fréquence de coupure.
- Contrôle de la résonance.
- Réglage de volume manuel post-filtre (makeup gain).
- Registres de contrôle indépendants (MMIO $FF8900, accès octet).
- Détection logicielle par **cookie matériel AT25** (registre COOKIE) et registres ID/REV.
- Émulation logicielle STonSynth.
- Implémentation FPGA.
- Tests de conformité et de non-régression.

### 1.2 Fonctions exclues (révision A)

- Deuxième PSG, SID, synthèse FM.
- VCF analogique, saturation/drive dédié.
- Enveloppe ADSR autonome pour le filtre.
- Filtrage indépendant par canal.
- Effets supplémentaires.
- Interface graphique (programme 68000 : console TOS uniquement).
- Modification du TOS.
- **Installation logicielle du cookie (TSR / AUTO-folder / cookie-jar RAM)** : la détection est matérielle (registre COOKIE en MMIO), aucun programme résident n'est requis ni souhaité.
- **Tout alias des registres AT2150 sur les ports YM historiques** ($FF8800/$FF8802) : interdit par la section 3.1.

Ces fonctions pourront être étudiées pour une éventuelle révision AT2150B.

## 2. Architecture matérielle

### 2.1 Architecture cible

Chaîne de traitement audio :

1. Écritures du Motorola 68000 vers les registres YM2149 ($FF8800/$FF8802, décodage 4 bits historique).
2. Décodage des registres par le cœur Atari ST historique.
3. Génération des trois canaux sonores.
4. Mixage mono historique.
5. Sélection entre chemin audio original et filtre numérique AT2150A.
6. Chaîne de sortie audio historique.

Chaîne de contrôle du filtre (indépendante) :

1. Écritures/lectures du Motorola 68000 par `MOVE.B` dans la fenêtre MMIO $FF8900–$FF8913.
2. Registres AT2150A (CTRL, CUTOFF, RESONANCE, VOLUME, STATUS, ID, REV, COOKIE).

Le filtre est inséré après la sommation des trois canaux YM2149. Il ne modifie ni les oscillateurs, ni les compteurs, ni les enveloppes du PSG.

### 2.2 Modules FPGA concernés

Le point exact d'insertion du filtre doit être déterminé après inspection du HDL. Il est interdit de supposer la fréquence ou le format du signal audio sans les mesurer dans le cœur effectivement utilisé.

### 2.3 Gestion de la vidéo

Le premier prototype conserve le système vidéo. La suppression des composants graphiques constitue une étape ultérieure, indépendante de l'implémentation du filtre. Les économies de ressources FPGA seront évaluées à partir des rapports Quartus.

## 3. Rétrocompatibilité

### 3.1 Registres YM2149 historiques

Les adresses Atari ST ($FF8800/$FF8802) sont conservées. Le comportement existant doit être conservé pour : les accès octet et mot, les registres réservés, les bits inutilisés, les ports GPIO, les délais, les effets de bord, les interruptions et périphériques associés. Les registres réservés du YM2149 ne doivent pas être réutilisés pour l'extension.

**Règle figée (décision 1)** : le sélecteur écrit sur $FF8800 est décodé sur **4 bits comme sur un YM2149 historique, toujours** — même quand l'AT2150A est présent, même en bypass. Les valeurs de sélecteur 16–23 aliasent donc les registres YM 0–7 exactement comme sur un YM2149 seul. **Aucun registre AT2150 n'est accessible via $FF8800/$FF8802** : il n'existe aucun alias, aucun mode dérogatoire. L'accès à l'extension se fait exclusivement par la fenêtre MMIO indépendante (section 4). La détection ne repose **jamais** sur le wrapping des sélecteurs (section 4.9).

### 3.2 Comportement au reset (figé)

Après chaque reset :

| Paramètre | Valeur | Macro |
|---|---|---|
| CTRL | 0 (EN=0 bypass, MODE=LP) | — |
| CUTOFF | 80 (≈ 1,4 kHz) | `AT2150_DEFAULT_CUTOFF` |
| RESONANCE | 0 | `AT2150_DEFAULT_RESONANCE` |
| VOLUME | 64 (gain unitaire) | `AT2150_DEFAULT_VOLUME` |
| Intégrateurs (ic1eq, ic2eq) | vides (0) | — |
| CLIP (STATUS bit1) | 0 | — |

Aucun preset ne doit être restauré implicitement.

### 3.3 Bypass

Quand CTRL.EN = 0, la sortie audio utilise directement le chemin historique. Le bypass n'introduit : aucune quantification supplémentaire, aucun changement de gain, aucun délai supplémentaire, aucun dithering, aucun resampling. La sortie numérique doit être **bit-identique** à celle du cœur de référence, au point de comparaison défini. VOLUME ne s'applique qu'au chemin filtré : en bypass, la sortie reste bit-identique quel que soit VOLUME.

### 3.4 Transitions

Activation du filtre (EN 0→1) : intégrateurs remis à zéro, traitement filtré activé. Désactivation (EN 1→0) : le PSG n'est pas réinitialisé, aucun registre YM modifié, chemin audio original rétabli. **Le changement de MODE ne remet pas les intégrateurs à zéro** (section 4.4). Les transitions peuvent produire un clic ; aucun crossfade automatique n'est imposé dans AT2150A.

### 3.5 Contraintes temporelles

L'extension ne doit pas : ajouter de cycles d'attente aux transactions YM, modifier le fonctionnement du MFP, modifier l'ACIA MIDI, modifier les interruptions historiques, perturber l'arbitrage mémoire.

### 3.6 Baseline YM2149 normative (horloges et enveloppes)

Cette section fige le comportement temporel de référence du PSG historique, utilisé comme baseline pour les tests de non-régression (section 7). Référence : manuel Yamaha YM2149 (R2, R6). Horloge maître : fMaster = 2 MHz ; l'émulation STonSynth avance par pas à 250 kHz (fMaster/8).

**Divideurs (figés)** :

| Générateur | Formule | Implémentation à 250 kHz |
|---|---|---|
| Tone (canal) | fT = fMaster / (16·TP) | demi-période = TP pas, période complète = 2·TP pas (bascule tous les TP pas) |
| Bruit | fN = fMaster / (16·NP) | avancement du LFSR tous les 2·NP pas |
| Enveloppe | fE = fMaster / (256·EP) | un pas d'enveloppe tous les EP pas, 32 pas par cycle |

Exemples de contrôle : TP = 478 → fT = 261,5 Hz (do4) ; TP = 0 est traité comme TP = 1. NP = 0 traité comme NP = 1 ; EP = 0 traité comme EP = 1.

**Formes d'enveloppe (figées)** — registres de forme 0x0–0xF, bits : CONT=bit3, ATT=bit2, ALT=bit1, HOLD=bit0. Niveau sur 5 bits (0..31). Algorithme : à chaque pas d'enveloppe, le compteur avance dans la direction courante (ATT=1 : montée 0→31 ; ATT=0 : descente 31→0) ; en fin de course : si CONT=0, le compteur **s'arrête au niveau final de la course unique** (les bits ALT/HOLD sont ignorés) ; si CONT=1, ALT inverse la direction et HOLD arrête le compteur (les deux combinés : inversion puis arrêt, le niveau tenu est l'extrémité opposée).

| Forme | Bits (CONT ATT ALT HOLD) | Comportement normatif |
|---|---|---|
| 0x0–0x3 | 0 0 x x | descente unique 31→0, puis **maintien à 0** |
| 0x4–0x7 | 0 1 x x | montée unique 0→31, puis **maintien au niveau max (31)** |
| 0x8 | 1 0 0 0 | descentes répétées (31→0 en boucle) |
| 0x9 | 1 0 0 1 | descente 31→0, puis maintien à 0 |
| 0xA | 1 0 1 0 | descentes/montées alternées en boucle (triangle) |
| 0xB | 1 0 1 1 | descente 31→0, puis maintien à 31 |
| 0xC | 1 1 0 0 | montées répétées (0→31 en boucle) |
| 0xD | 1 1 0 1 | montée 0→31, puis maintien à 31 |
| 0xE | 1 1 1 0 | montées/descentes alternées en boucle (triangle) |
| 0xF | 1 1 1 1 | montée 0→31, puis maintien à 0 |

Réécrire le registre de forme (registre 13) réinitialise l'enveloppe (nouvelle course).

## 4. Interface de contrôle AT2150A

### 4.1 Adresse de base (figée)

**AT2150_BASE = $FF8900** : trou d'I/O inutilisé du ST, juste après le PSG, jamais touché par le TOS. La fenêtre décodée occupe **$FF8900–$FF8913** (registres + cookie).

**Erratum (ajouté en 0.3, arbitrage propriétaire du 21/12/2026)** : sur le core
MiST, la plage $FF8900–$FF893F est déjà dévolue au **son DMA STE / Microwire
historique en mode STE** (`ste_dma_snd.v`). La fenêtre AT2150A n'y est donc
décodée **qu'en mode ST (!ste)**, le gating étant porté par le signal
`ste_dma_snd_sel` effectivement consommé par `ste_dma_snd.v` (jamais une
recopie divergente du calcul de `ste`). Formulation de l'écart documenté :
« l'AT2150A n'est décodé qu'en mode ST (!ste) ; en mode STE, la plage
$FF8900–$FF8913 reste dévolue au DMA sound historique ». Le mode STE reste
100 % historique (DMA sound et Microwire intacts, aucune régression pour les
programmes STE existants) ; en mode STE, la lecture du cookie par MIDISYN
retourne les registres DMA sound (≠ "AT25") → chemin YM2149 pur, aucune
écriture MMIO, pas de bus error (détection non destructive, 4.9). Note pour
une révision ultérieure (hors M3) : si un DMA audio était réintroduit, il ne
pourrait pas reprendre $FF8900 en mode ST sans relocaliser l'AT2150A
(refonte spec + vecteurs + MIDISYN) ; à traiter dans une révision B/C avec
fenêtre redécoupée.

**Comportement en l'absence d'AT2150A (figé)** : toute implémentation (STonSynth, core MiST) **doit décoder la fenêtre même sans AT2150A** : lecture → retour **0**, **jamais de bus error** ; écriture → ignorée. La détection par lecture du cookie est ainsi non destructive et portable.

### 4.2 Convention d'accès (figée)

- Accès 68000 par **`MOVE.B` (octet)** aux offsets pairs (un accès au lieu de deux par écriture : plus de poignée de main sélecteur/donnée).
- Les registres sont des octets ; un accès mot 16 bits aligné reste toléré : en big-endian, une lecture mot à l'offset pair retourne le registre dans l'octet de poids fort et zéro dans l'octet de poids faible (offset impair) ; à l'écriture, seul l'octet à l'offset pair est pris en compte.
- Offsets impairs : lecture 0, écriture ignorée (exception : les 4 octets du cookie, section 4.9, qui occupent des offsets consécutifs +$10..+$13).
- Ordre big-endian du Motorola 68000.

### 4.3 Carte des registres

Offsets en octets à partir de AT2150_BASE ($FF8900) :

| Offset | Adresse | Registre | Accès | Valeur / plage |
|---|---|---|---|---|
| +$00 | $FF8900 | ID | lecture seule | $50 (identifiant AT2150A) |
| +$02 | $FF8902 | REV | lecture seule | $01 (révision du silicium) |
| +$04 | $FF8904 | CTRL | lecture/écriture | EN (bit 0), MODE (bits 2:1) |
| +$06 | $FF8906 | CUTOFF | lecture/écriture | 0..127 |
| +$08 | $FF8908 | RESONANCE | lecture/écriture | 0..15 (bits 3:0 ; bits 7:4 ignorés, lus à zéro) |
| +$0A | $FF890A | STATUS | lecture seule | voir 4.5 |
| +$0C | $FF890C | VOLUME | lecture/écriture | 0..127 |
| +$0E | $FF890E | réservé | — | lecture 0, écriture ignorée |
| +$10..+$13 | $FF8910–$FF8913 | COOKIE | lecture seule | ASCII "AT25" ($41 $54 $32 $35), 0 si absent — voir 4.9 |
| +$14 et suivants | — | non définis | — | lectures à zéro, écritures ignorées |

ID : $50 en octet faible. Un programme identifie la version du silicium par ID/REV **une fois la présence établie par le cookie** (4.9). STATUS : registre de statut (lecture seule). Aucune interruption matérielle générée par l'AT2150A.

### 4.4 Registre CTRL

- Bit 0 : EN (activation du filtre).
- Bits 2:1 : MODE (00 = LP, 01 = BP, 10 = HP ; 11 réservé).
- **Le changement de mode ne remet pas les intégrateurs à zéro.**
- Bits 7:3 réservés : ignorés à l'écriture, lus à zéro.
- **Exigence logicielle (figée)** : MODE (CC75) et EN (CC76) partageant le même registre CTRL, toute écriture logicielle de l'un des deux champs **doit être un read-modify-write préservant l'autre champ** (section 4.11).

### 4.5 Registre STATUS (figé)

Lecture seule :

- **Bit 0 : EN** — miroir de CTRL.EN.
- **Bit 1 : CLIP** — sticky : positionné à 1 dès qu'une saturation arithmétique se produit sur le chemin filtré (produit, état v1/v2/v3, mise à jour d'intégrateur ou sortie) ; **reste à 1 jusqu'à la lecture de STATUS, qui l'auto-efface**.
- Bits 7:2 = 0.

Aucune interruption matérielle associée.

### 4.6 Registre CUTOFF

Valeurs autorisées : 0..127 (7 bits, aligné sur un MIDI Control Change ; CC74 s'écrit tel quel). Mapping en section 5.2. Valeurs 128..255 : ignorées à l'écriture (registre non modifié). Défaut au reset : 80 (`AT2150_DEFAULT_CUTOFF`).

### 4.7 Registre RESONANCE

Valeurs autorisées : 0..15 (bits 3:0 ; bits 7:4 ignorés à l'écriture et lus à zéro). Mapping en section 5.3. La couche MIDI recommandée convertit un CC 7 bits par décalage à droite de 3 (valeur >> 3). Défaut au reset : 0 (`AT2150_DEFAULT_RESONANCE`).

### 4.8 Registres non définis

Les lectures retournent zéro, les écritures sont ignorées. Aucun alias volontaire, aucun effet collatéral. Les accès non alignés relèvent du comportement normal du Motorola 68000.

### 4.9 Détection logicielle : le cookie matériel AT25 (figé, réécrit en 0.2)

L'AT2150A est détecté par un **registre matériel COOKIE en lecture seule**, 4 octets à **AT2150_BASE + $10..$13** ($FF8910–$FF8913), retournant l'ASCII **"AT25"** ($41 $54 $32 $35) quand l'AT2150A est présent, **0 si absent**.

- **ID = $50 / REV = $01** identifient la version du silicium **une fois la présence établie** par le cookie.
- **Détection 68000 (figée)** : 4 lectures octet + comparaison, **aucune écriture**, non destructive, jamais de bus error (cf. 4.1).
- La détection ne repose **jamais** sur le wrapping des sélecteurs YM (interdit par 3.1).
- Séquence recommandée pour un programme 68000 : lire les 4 octets du cookie ; si "AT25", lire ID et REV pour connaître le silicium ; si le cookie est absent, considérer l'extension absente, **ne jamais écrire dans la fenêtre** et suivre un chemin YM2149 pur.

*Note de révision : ce mécanisme matériel remplace le cookie-jar RAM (_p_cookies en $5A0) et l'utilitaire résident (TSR/AUTO) décrits en rev 0.1 section 4.9, désormais abandonnés. Le cookie _SND historique reste inchangé.*

### 4.10 Registre VOLUME

Valeurs autorisées : 0..127 (7 bits, aligné sur un MIDI Control Change ; CC7 « Channel Volume » s'écrit tel quel).

Gain appliqué en sortie du filtre, sur le chemin filtré uniquement :

$$gain(v) = \frac{v}{64}$$

- VOLUME = 64 : gain unitaire (valeur par défaut au reset, `AT2150_DEFAULT_VOLUME`).
- VOLUME = 127 : gain ≈ ×1,98, soit environ +6 dB.
- VOLUME = 0 : silence.
- Valeurs 128..255 : ignorées à l'écriture (registre non modifié).

Justification et limites :

- Le filtrage LP atténue l'énergie hors bande, donc le niveau perçu baisse naturellement : une compensation manuelle post-filtre est le mécanisme standard (makeup gain). Ce réglage est manuel : aucune compensation automatique de gain n'est prévue (section 5.7 inchangée).
- Le bypass n'est pas affecté : VOLUME ne s'applique qu'au chemin filtré (CTRL.EN = 1). En bypass, la sortie reste bit-identique au cœur de référence, quel que soit VOLUME.
- **Arithmétique (figée, décision 2)** : le gain est représenté en **Q2.30** (plage ±3,9999998, section 5.6), qui représente exactement gain(v) = v/64 jusqu'à ≈ ×1,98 **sans saturation** — le Q1.23 de la rev 0.1 (max ≈ 0,99999988) était incapable de le représenter dès v = 64.
- À forte résonance et fort volume simultanés, la saturation de sortie reste le comportement nominal attendu, documenté et signalé par STATUS.CLIP ; il n'est pas corrigé.
- L'implémentation multiplie la sortie sélectionnée (LP, BP ou HP) par le gain, avec la même troncature vers zéro en Q2.30 que le reste du chemin DSP (section 5.6). Le gain est capturé à la frontière d'échantillon en même temps que (CUTOFF, RESONANCE).

### 4.11 Contrat du programme 68000 (figé)

Le programme pilote (MIDISYN.TOS, généré par `build_midisyn.py`) doit respecter :

1. **Détection au boot obligatoire avant toute écriture AT2150** : lecture du cookie AT25 (4.9) ; si absent, **ne jamais écrire dans la fenêtre MMIO** (sur un vrai YM2149, l'ancien alias écrasait les registres YM 2/3/4/6) et suivre un **chemin YM2149 pur fonctionnel**.
2. **Sonde protégée contre le bus error (arbitrage propriétaire du 20/12/2026)** : sur un ST stock / Hatari sans AT2150, la lecture de $FF8910 provoque un bus error (adresse non décodée — constaté par probe Hatari, MIDISYN v7 plantait au boot). Le programme 68000 **doit protéger la sonde par un gestionnaire de bus error temporaire** (vecteur $08 sauvegardé/restauré ; le handler abandonne le frame d'exception et rejoint le chemin YM2149). La détection reste non destructive : aucune écriture dans la fenêtre MMIO. Ainsi le même binaire fonctionne sur STonSynth, MiST (moddé ou non) et ST stock.
3. **Écritures AT2150 par `MOVE.B` directs** dans la fenêtre MMIO $FF8900 (offsets pairs, 4.2) — plus de poignée de main sélecteur/donnée.
4. **CC75 (MODE) et CC76 (EN) en read-modify-write sur CTRL**, préservant l'autre champ, **sans reset des intégrateurs** au simple changement de MODE.
5. **Mapping MIDI inchangé** : CC7→VOLUME, CC74→CUTOFF, CC71→RESONANCE (>>3), CC75→MODE (CTRL bits 2:1, LP=0/BP=1/HP=2 ; seuils <43 = LP, 43–84 = BP, ≥85 = HP), CC76→EN (CTRL bit 0, off <64).
6. Console TOS uniquement, pas d'interface graphique.
7. Le même binaire doit fonctionner à l'identique sur STonSynth, sur la cible matérielle (MiST) et sur un cœur Atari ST historique sans AT2150A.

## 5. Spécification DSP

### 5.1 Domaine numérique

Fs = 48000 Hz (cible de conception, domaine émulateur STonSynth). Signal mono. Format interne : **fixe signé Q2.30** (section 5.6) — remplace le Q1.23 de la rev 0.1. Le convertisseur d'entrée adapte le signal historique du YM2149 (unipolaire, voir 5.7) ; le convertisseur de sortie restitue le format natif de la chaîne audio cible. Le bypass contourne intégralement ces conversions.

**Domaine FPGA figé (ajouté en 0.3, arbitrage propriétaire du 21/12/2026)** :
sur le core MiST, le filtre tourne à **Fs = 2 MHz natif** — cadence réelle du
chemin audio YM du core (qualifiée par inspection HDL : `audio.v` instance
YM2149 `.CLK(clk_2)` ; `YM2149_volmix.vhd` `p_op_mixer` met à jour
`O_AUDIO_L/R` à chaque front montant de CLK). La LUT est recalculée à
Fs = 2 MHz (formules 5.5 et mapping fc(c) en Hz inchangés) ; le TPT préserve
la réponse analogique quelle que soit Fs. L'émulateur STonSynth reste à
48 kHz (plateforme de développement) ; son écart avec la référence 2 MHz est
assumé et documenté (≤ 1 LSB int16 mesuré à 48 kHz, voir 6.2 et 7.3). Si une
cible future impose une autre cadence native, les largeurs de LUT figées en
5.4 devront être re-mesurées (elles sont vérifiées à la construction du
modèle).

### 5.2 Mapping de CUTOFF

$$f_c(c) = 40 \times \left(\frac{12000}{40}\right)^{c/127}, \quad c \in [0,127]$$

- CUTOFF = 0 : 40 Hz.
- CUTOFF = 127 : 12 000 Hz.
- Progression logarithmique.

La plage 0..127 correspond exactement à la résolution d'un message MIDI Control Change (7 bits) : une valeur CC peut être écrite telle quelle dans CUTOFF, sans conversion. Les valeurs 128..255 sont ignorées à l'écriture (le registre n'est pas modifié).

### 5.3 Mapping de RESONANCE

$$Q(r) = 0.5 + 3.5 \times \frac{r}{15}, \quad r \in [0,15], \qquad k = \frac{1}{Q}$$

- RESONANCE = 0 : Q = 0,5, **k = 2,000**.
- RESONANCE = 1 : Q ≈ 0,7333, k ≈ 1,3636.
- RESONANCE = 2 : Q ≈ 0,9667, k ≈ 1,0345.
- RESONANCE = 15 : Q = 4, k = 0,25.

**Exigence figée (décision 2)** : k = 1/Q pour RESONANCE = 0..15 doit être **représentable exactement en Q2.30 sans saturation** (le Q1.23 de la rev 0.1 saturait k à Q23_MAX pour r = 0, 1, 2, rendant la sortie HP = x − k·v1 − v2 incorrecte).

### 5.4 Coefficients

Coefficients déterministes : pré-calculés dans une LUT ou calculés à l'initialisation. **Stockage au plus proche (llround)** en Q2.30 (section 5.6). Aucune fonction trigonométrique ou division dans le chemin audio temps réel du FPGA.

**Décomposition LUT partielle figée pour le FPGA (ajoutée en 0.3, arbitrage
propriétaire du 21/12/2026)** — largeurs mesurées à Fs = 2 MHz et vérifiées à
la construction du modèle (`tools/at2150_model.py` lève une erreur si une
valeur dépasse sa largeur) :

| Élément | Contenu | Largeur figée | Volumes |
|---|---|---|---|
| `a1delta[c][r]` | delta = 2^30 − a1 (décodage : un additionneur) | **27 bits** (max 39 367 229) | 2048 entrées (index c·16+r) |
| `g[c]` | g = tan(π·fc(c)/Fs) quantifié Q2.30 | **26 bits** (max 20 241 954) | 128 entrées |
| `k[r]` | k = 1/Q(r) quantifié Q2.30 | **33 bits** (max 2^31, k=2,000 à r=0) | 16 entrées |

Total **59 152 bits ≈ 8 M9K** (sur 22 M9K libres du core épuré) — motivation :
préserver les M9K pour la révision B (drive AT2151A, LUT de courbe estimée
12–13 M9K ; 8 + 13 = 21/22 passe, une LUT complète de 20 M9K ne passerait pas).

**Ordre des produits (figé)** : a1 = 2^30 − delta ; **a2 = (g·a1) >> 30** puis
**a3 = (g·a2) >> 30** — produits chaînés dans cet ordre, troncature vers zéro
à chaque étape (division entière, pas décalage arithmétique ; valeurs
positives et jamais saturantes par construction → clamp SANS signalement
CLIP, comme le stockage LUT de 5.6). Le modèle de référence
`tools/at2150_model.py` (arithmétique 'fpga', dite « matériau-réaliste »)
réplique exactement cette arithmétique : les vecteurs de référence (7.3) sont
générés depuis ce modèle et le cross-check FPGA est **bit-exact, sans
tolérance** (5.6 stricte). Ces produits sont recalculés à chaque écriture
CUTOFF/RESONANCE dans le domaine clk_32 du core, bien avant la frontière
d'échantillon suivante (5.8).

### 5.5 Algorithme SVF TPT (State Variable Filter, transformation trapézoïdale)

Pour chaque échantillon :

$$g = \tan\left(\frac{\pi f_c}{F_s}\right), \quad k = \frac{1}{Q}, \quad a_1 = \frac{1}{1+g(g+k)}, \quad a_2 = g \cdot a_1, \quad a_3 = g \cdot a_2$$

Calcul des états :

$$v_3 = x - ic2eq, \quad v_1 = a_1 \cdot ic1eq + a_2 \cdot v_3, \quad v_2 = ic2eq + a_2 \cdot ic1eq + a_3 \cdot v_3$$

Mise à jour :

$$ic1eq = 2v_1 - ic1eq, \quad ic2eq = 2v_2 - ic2eq$$

Sorties :

$$LP = v_2, \quad BP = v_1, \quad HP = x - k \cdot v_1 - v_2$$

Une seule sortie est sélectionnée par MODE.

### 5.6 Précision numérique (figée — Q2.30)

- **Format** : fixe signé **Q2.30** — 30 bits fractionnaires, partie entière de 2 bits + signe, **plage [−4 ; +4−2⁻³⁰] (±3,9999998)**. Stockage dans des mots de **64 bits** (33 bits sont nécessaires : signe + 2 bits entiers + 30 fractionnaires). Remplace le Q1.23 de la rev 0.1 (Q23_MAX ≈ 0,99999988), incapable de représenter k = 2 ni le gain max ≈ ×1,98.
- **Stockage des LUT** : valeur au plus proche (`llround(coef × 2³⁰)`).
- **Exécution** : multiplications **64 bits** (produit étendu), **décalage de 30 bits**, **troncature vers zéro** (division entière, pas décalage arithmétique) après chaque produit.
- **Saturation** à la plage Q2.30 **après chaque produit**, puis sur **v1, v2, v3** et sur les mises à jour d'état ic1eq/ic2eq ; saturation de sortie lors de la conversion vers le format natif.
- **Représentabilité exacte exigée, sans saturation** : k = 1/Q pour RESONANCE = 0..15 (k = 2,000 à r = 0) et gain VOLUME = v/64 (jusqu'à ≈ 1,98).
- L'ordre exact des opérations est défini par le modèle logiciel de référence (STonSynth). Les optimisations FPGA devront produire les mêmes vecteurs PCM ou respecter une tolérance explicitement approuvée.
- Toute saturation sur le chemin filtré positionne STATUS.CLIP (section 4.5).

### 5.7 Stabilité et conversion d'entrée (documentée en 0.2)

L'implémentation doit éviter les débordements arithmétiques, borner les états internes, contrôler les saturations, rester stable aux valeurs extrêmes de cutoff et de résonance. Aucune compensation automatique de gain n'est prévue ; la compensation est manuelle via le registre VOLUME (section 4.10).

**Conversion d'entrée (documentée)** : le mix YM2149 est **unipolaire** (0..32767, jamais négatif). Historiquement (rev 0.1, Q1.23) : `x = ym_sample << 7`, soit environ **±0,5 de pleine échelle**. En Q2.30, la conversion équivalente **à même échelle** est `x = ym_sample << 14` (et la conversion de sortie `y >> 14`, saturée vers int16), ce qui conserve le point de fonctionnement ~0,5 pleine échelle au regard de 5.1 et permet aux saturations de 5.6 et à STATUS.CLIP de rester significatifs. **Le bypass n'est pas modifié** (sortie bit-identique, section 3.3). Le niveau d'entrée est calibré pour éviter une saturation permanente à forte résonance.

### 5.8 Mise à jour des paramètres

Les écritures doivent devenir visibles au plus tard au prochain échantillon audio après synchronisation entre domaines d'horloge. Le couple (CUTOFF, RESONANCE) — et le gain VOLUME — doit être capturé atomiquement à la frontière d'échantillon. Le changement de mode ne remet pas les intégrateurs à zéro. Le lissage des paramètres n'est pas obligatoire.

## 6. Contrat d'implémentation STonSynth / FPGA

### 6.1 Organisation logicielle recommandée

Séparer :

- Les définitions des registres.
- Le modèle DSP de référence.
- La génération des coefficients.
- L'adaptateur STonSynth.
- L'adaptateur FPGA.
- Les tests de conformité.

Le programme Motorola 68000 doit rester indépendant de SDL2. Il utilise uniquement les registres matériels, les constantes de contrôle et la détection par cookie (4.9).

### 6.2 Exigences spécifiques STonSynth (ajoutées en 0.2)

- **Un seul verrou SDL par transaction MMIO** : pas de double verrouillage imbriqué (un appelant ne doit pas verrouiller puis appeler une fonction qui reverrouille).
- La fenêtre **$FF8900–$FF8913 est décodée dans la table d'I/O** (`stonxcpu/iotab.c`) et routée vers `at2150_read_w()` / `at2150_write_w()` ; en l'absence d'AT2150, lectures → 0, écritures ignorées, jamais de bus error (4.1).
- **$FF8800/$FF8802 ne donnent accès à aucun registre AT2150**, quel que soit l'état de `at2150_present` (3.1).
- **Toute divergence de comportement entre STonSynth et un vrai TOS / MiST doit être signalée et documentée.**
- **Divergences documentées (ajoutées en 0.3, arbitrages du 21/12/2026)** :
  - **Mode STE (core MiST)** : la fenêtre $FF8900–$FF8913 n'y est pas décodée
    AT2150 (erratum 4.1) — elle reste le DMA sound STE historique ; MIDISYN y
    prend le chemin YM2149 pur (cookie ≠ "AT25"), sans écriture MMIO.
  - **Émulateur vs référence 2 MHz** : l'émulateur (LUT complète, 48 kHz,
    inchangé) déviera jusqu'à **≤ 1 LSB int16** du set de vecteurs 2 MHz
    (mesuré à 48 kHz : `python3 tools/at2150_model.py --gap48k`). Assumé :
    l'émulateur est la plateforme de développement, le set 2 MHz est la
    référence de l'instrument ; la conformité de l'émulateur est portée par
    les suites existantes, indépendantes de `vectors/`.

## 7. Tests d'acceptation

### 7.1 Test de rétrocompatibilité obligatoire

Exécuter un programme Atari ST historique utilisant exclusivement le YM2149. Comparer : écritures de registres, enveloppes, événements temporels, GPIO, flux audio numérique. Comparaison entre le cœur de référence non modifié et le cœur AT2150A avec filtre désactivé. **Toute divergence est une non-conformité.** Le bypass doit être démontré **bit-identique contre une baseline YM2149 de référence externe** (vecteurs PCM), pas par comparaison du code à lui-même.

### 7.2 Tests de conformité AT2150A

- **Détection cookie AT25** : avec extension, le cookie "AT25" est lu en $FF8910–$FF8913, ID=$50/REV=$01 cohérents ; sans extension (cœur historique pur), le même binaire de détection s'exécute sans crash, **sans aucune écriture MMIO**, sans modifier aucun registre YM et sans altérer le son ; lectures de la fenêtre → 0, jamais de bus error.
- **Reset** : valeurs de la section 3.2 (CTRL=0, CUTOFF=80, RESONANCE=0, VOLUME=64, intégrateurs vides, CLIP=0).
- **STATUS/CLIP** : bit0 miroir de EN ; bit1 sticky positionné sur saturation du chemin filtré, auto-effacé par lecture.
- **Bypass bit-identique** (7.1).
- **HP avec résonances 0, 1, 2** : k = 2,000 / 1,3636 / 1,0345 représentés sans saturation (5.3, 5.6) ; sortie HP = x − k·v1 − v2 correcte.
- **Les 16 formes d'enveloppe** de la section 3.6 (les tests rev 0.1 ne couvraient que 0x09).
- **Divideurs YM2149** de la section 3.6 : tone (TP=478 → 261,5 Hz), enveloppe, bruit inchangé.
- **Transitions de MODE sans reset d'intégrateurs** (4.4) ; transition EN 0→1 avec reset des intégrateurs (3.4).
- **Extrema CUTOFF (0 et 127) et VOLUME (0 et 127)**, écritures 128..255 ignorées.
- **Read-modify-write CTRL** : CC75 puis CC76 (et inversement) préservent l'autre champ (4.11).
- **Non-régression** des tests CUTOFF/VOLUME existants.

### 7.3 Vecteurs PCM de référence

Générer et archiver : bypass bit-identique contre un cœur YM2149 historique de référence ; HP avec résonances 0/1/2 ; les 16 formes d'enveloppe ; transitions de MODE sans reset d'intégrateurs ; extrema CUTOFF/VOLUME. Ces vecteurs servent de référence commune STonSynth / FPGA.

**Domaine figé (amendé en 0.3, arbitrage propriétaire du 21/12/2026)** : les
25 vecteurs vivent dans le **domaine du DUT FPGA — Fs = 2 MHz** (leur raison
d'être est le cross-check FPGA bit-exact). Format `.raw` int16 little-endian
inchangé ; entrée = mix YM unipolaire int16 du programme standard rendu à
2 MHz par le modèle YM indépendant `tools/ym2149_ref.py` (AUDIO_FREQ = 2 MHz) ;
convention **x = ym16 << 14** (identique émulateur) ; sortie filtrée =
**y >> 14 saturée int16** ; longueur **uniforme 2 260 000 échantillons** pour
les 25 (condition du cross-check sur préfixe autorisé en M3.5 si la
simulation complète est trop lente, documentée au MANIFEST). Générés depuis
le modèle matériau-réaliste `tools/at2150_model.py` (arith 'fpga') par
`tools/gen_ref_vectors.py` ; MANIFEST + SHA256 régénérés, `--check` vérifie
la référence figée. Ancien set 48 kHz figé dans `vectors-48k-archive/` (preuve
C5/C6 dans l'historique git, commits 3cba48d / dffff38) — pas de double
maintenance.

## 8. Séquence d'implémentation

**Chantier de conformité (ordonné, décision du propriétaire du 20/12/2026)** — aucun changement de code avant validation de la spec rev 0.2 :

- **C0** : spec rev 0.2 écrite et **validée par le propriétaire** (pré-requis de tout ce qui suit).
- **C1** : supprimer l'alias sélecteurs YM 16–23 (`STORE_B_ff8802()` / `LOAD_B_ff8800()`) + corriger le double verrouillage SDL.
- **C2** : baseline YM2149 — corriger les divideurs tone/enveloppe (3.6) et les formes 0x4–0x7 ; balayer les 16 formes dans les tests.
- **C3** : passer le chemin filtre en Q2.30 (5.6) : LUTs, multiplications/saturations, k et VOLUME non saturés.
- **C4** : mettre à jour `build_midisyn.py` : fenêtre MMIO $FF8900 + cookie AT25 + read-modify-write CTRL (4.11).
- **C5** : générer les vecteurs PCM de référence (7.3).
- **C6** : non-régression : tests CUTOFF/VOLUME existants, compilation CMake+SDL2, MIDISYN.TOS régénéré et testé audio + MIDI (CC 7/71/74/75/76).

**Feuille de route FPGA (inchangée)** :

- **M0** — baseline : identifier le commit exact du cœur cible, la version Quartus, capturer les ressources FPGA utilisées, une référence audio YM2149, le TOS et les programmes de test. Livrable : baseline reproductible.
- **M1** — interface AT2150A : dans STonSynth, registres ID, REV, CTRL, bypass, détection par cookie. Valider les tests 7.2 associés. Aucun filtre DSP à ce stade.
- **M2** — modèle DSP de référence : SVF TPT, arithmétique Q2.30, LUT de coefficients, modes LP/BP/HP, tests de stabilité, golden vectors PCM.
- **M3** — implémentation FPGA : intégrer le filtre dans le cœur cible historique, conserver la vidéo. Vérifier : décodage MMIO $FF8900, synchronisation des registres, timing, audio, rétrocompatibilité, consommation des ressources. Qualifier la largeur des multiplicateurs nécessaires au Q2.30.
- **M4** — évolution headless : seulement après validation de M3.

## 9. Points ouverts bloquants

Les points suivants doivent être résolus avant de figer le RTL définitif, par inspection et mesure, jamais par hypothèse :

- ~~Adresse MMIO de l'extension~~ — **RÉSOLU en rev 0.2 : $FF8900 (figé, section 4.1)**.
- ~~Cadence et format audio exacts du chemin YM2149 du cœur cible~~ — **RÉSOLU en rev 0.3 (21/12/2026, inspection HDL)** : nouvel échantillon mix YM toutes les 1/2 MHz = **2 MHz** (`audio.v` `.CLK(clk_2)`, `YM2149_volmix.vhd` `p_op_mixer` à chaque front montant) ; format 10 bits unipolaire (silence = 0, max ≈ 1023, table `vol_table_array.vhd`) ; sortie native de la chaîne = **sigma-delta 15 bits signé à 32 MHz** (`sigma_delta_dac.v`, entrée `audio_mix` signée). Cadence filtre figée à 2 MHz natif (5.1).
- ~~Point d'insertion du filtre dans le HDL~~ — **RÉSOLU en rev 0.3 (inspection HDL, à confirmer par mesure M3.3)** : dans `audio.v`, après le mix mono des 3 canaux YM (sorties `O_AUDIO_L/R` de `YM2149_volmix`), avant la somme avec le chemin STE DMA sound et le sigma-delta ; bypass par mux amont, chemin historique intouché (3.3). Garde-fou : les GPIO PSG 14–15 (floppy `drv_side`/`drv_sel`/`fdc_wr_prot` via `port_a_out`, consommés par `dma.v`) ne doivent pas être affectés.
- ~~Format de sortie audio natif de la chaîne cible~~ — **RÉSOLU en rev 0.3** : voir ci-dessus (sigma-delta 15 bits signé @ 32 MHz ; conversion de sortie filtrée documentée en M3.3).
- Ressources FPGA disponibles après baseline, dont la largeur des multiplicateurs pour le Q2.30 (produits 64 bits, section 5.6) — **partiellement résolu en rev 0.3** : LUT partielle figée 59 152 bits ≈ 8 M9K (5.4) ; 132 éléments DSP 9-bit (66 DSP 18×18) tous libres au jalon M3.0 ; décomposition des produits et Fmax du domaine 32 MHz à mesurer aux jalons M3.2/M3.3 (rapports Fitter archivés dans `resultats/`).

## 10. Références techniques

- **R1.** Cœur Atari ST historique de référence : https://github.com/mist-devel/mist-board/tree/master/cores/mist
- **R2.** Yamaha YM2149 (datasheet) : https://map.grauw.nl/resources/sound/yamaha_ym2149.pdf
- **R3.** Architecture du filtre SID : https://sprites.org/reference/platforms/c64/audio/
- **R4.** Microchip AY8930 : https://www.ym2149.com/ay8930.pdf
- **R5.** SVF TPT : formulation mathématique proposée pour l'AT2150A. Le modèle exécutable et les vecteurs de référence sont produits pendant C5/M2.
- **R6.** Manuel Yamaha YM2149 (divideurs et formes d'enveloppe, baseline 3.6) : https://temlib.org/AtariForumWiki/index.php/Yamaha_YM2149_Manual

---

## Instructions à l'agent d'implémentation

Mission : implémenter progressivement l'AT2150A conformément à cette spécification (rev 0.2).

Contraintes impératives :

- Ne pas modifier le comportement historique du YM2149 (baseline 3.6).
- Ne pas modifier les adresses de ses registres.
- **Ne réintroduire aucun alias des registres AT2150 sur $FF8800/$FF8802** (3.1) ; détection uniquement par le cookie matériel AT25 (4.9).
- Ne pas introduire de régression sur les programmes Atari ST existants.
- Ne pas supposer une cadence audio de la cible.
- Ne pas supprimer les composants graphiques avant validation du filtre.
- Ne pas ajouter de fonctionnalités AT2150B.
- Ne pas modifier simultanément l'émulateur et le FPGA sans référence de comparaison.
- Conserver des tests reproductibles.
- Documenter toute divergence entre la spécification et l'implémentation, et **signaler tout écart de comportement entre STonSynth et un vrai TOS/MiST**.
- **Ne commencer aucun changement de code avant validation de la spec rev 0.2 par le propriétaire (C0).**

Méthode attendue, dans l'ordre : inspecter les sources existantes ; identifier les contraintes matérielles réelles ; qualifier les points ouverts ; implémenter une étape à la fois (C1→C6) ; exécuter les tests correspondants ; documenter les résultats.

## Définition du fini

- Un **.TOS identique** fonctionne sur STonSynth et sur MiST (core ST), avec **détection AT25 au boot** : chemin AT2150 complet si cookie présent, **chemin YM2149 pur sinon**, sans jamais altérer les registres YM historiques.
- **Bypass démontré bit-identique** contre une baseline YM2149 de référence (vecteurs PCM, pas comparaison du code à lui-même).
- **Spec rev 0.2 complète** (reset, STATUS, cookie AT25, arithmétique Q2.30 figée) **cohérente avec l'implémentation**.

Critère de réussite final : l'AT2150A est conforme lorsque :

- Un programme Atari ST historique fonctionne sans modification.
- Le bypass restitue exactement le signal numérique historique.
- Les registres de l'extension sont accessibles sans interférence (MMIO $FF8900 uniquement).
- Les trois modes de filtrage fonctionnent.
- Le filtre reste stable aux valeurs extrêmes.
- STonSynth et la cible matérielle produisent des résultats conformes aux mêmes vecteurs de référence.
- La consommation FPGA est mesurée et documentée.
