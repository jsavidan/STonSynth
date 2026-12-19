AT2150A — Atari-compatible Programmable Sound Generator with Shared Resonant Filter





Révision : 0.1



Date : 18 décembre 2026



Statut : proposition normative pour prototype



Plateforme de développement : STonSynth



Plateforme matérielle cible : FPGA, cœur Atari ST historique



Architecture : Motorola 68000 + YM2149 + filtre numérique résonant partagé

1. Résumé et invariants

L'AT2150A est constitué de :





Un générateur sonore YM2149 conservant son comportement historique.



Un filtre numérique résonant commun aux trois canaux.



Une interface de registres indépendante pour contrôler le filtre.



Un bypass matériel garantissant la rétrocompatibilité.

Le Motorola 68000 doit continuer à exécuter les logiciels Atari ST existants sans recompilation. L'extension est désactivée après chaque reset.

0.1 Exigences impératives

Ces exigences priment sur toute optimisation matérielle ou logicielle.

1.1 Fonctions incluses (révision A)





PSG historique à trois canaux.



Générateur de bruit partagé du YM2149.



Enveloppe matérielle historique du YM2149.



Mixage mono historique.



Filtre résonant partagé.



Trois modes de filtrage : Low-pass (LP), Band-pass (BP), High-pass (HP).



Bypass matériel.



Contrôle de la fréquence de coupure.



Contrôle de la résonance.



Réglage de volume manuel post-filtre (makeup gain).



Registres de contrôle indépendants.



Détection logicielle par cookie jar (AT25) et registre ID.



Émulation logicielle STonSynth.



Implémentation FPGA.



Tests de conformité et de non-régression.

1.2 Fonctions exclues (révision A)





Deuxième PSG, SID, synthèse FM.



VCF analogique, saturation/drive dédié.



Enveloppe ADSR autonome pour le filtre.



Filtrage indépendant par canal.



Effets supplémentaires.



Interface graphique.



Modification du TOS.

Ces fonctions pourront être étudiées pour une éventuelle révision AT2150B.

2. Architecture matérielle

2.1 Architecture cible

Chaîne de traitement audio :





Écritures du Motorola 68000 vers les registres YM2149.



Décodage des registres par le cœur Atari ST historique.



Génération des trois canaux sonores.



Mixage mono historique.



Sélection entre chemin audio original et filtre numérique AT2150A.



Chaîne de sortie audio historique.

Le filtre est inséré après la sommation des trois canaux YM2149. Il ne modifie ni les oscillateurs, ni les compteurs, ni les enveloppes du PSG.

2.2 Modules FPGA concernés

Le point exact d'insertion du filtre doit être déterminé après inspection du HDL. Il est interdit de supposer la fréquence ou le format du signal audio sans les mesurer dans le cœur effectivement utilisé.

2.3 Gestion de la vidéo

Le premier prototype conserve le système vidéo. La suppression des composants graphiques constitue une étape ultérieure, indépendante de l'implémentation du filtre. Les économies de ressources FPGA seront évaluées à partir des rapports Quartus.

3. Rétrocompatibilité

3.1 Registres YM2149 historiques

Les adresses Atari ST ($FF8800/$FF8802) sont conservées. Le comportement existant doit être conservé pour : les accès octet et mot, les registres réservés, les bits inutilisés, les ports GPIO, les délais, les effets de bord, les interruptions et périphériques associés. Les registres réservés du YM2149 ne doivent pas être réutilisés pour l'extension.

3.2 Comportement au reset

Après chaque reset : extension désactivée (bypass), états du filtre remis à zéro, CUTOFF et RESONANCE à leurs valeurs par défaut, VOLUME = 64 (gain unitaire). Aucun preset ne doit être restauré implicitement.

3.3 Bypass

Quand CTRL.EN = 0, la sortie audio utilise directement le chemin historique. Le bypass n'introduit : aucune quantification supplémentaire, aucun changement de gain, aucun délai supplémentaire, aucun dithering, aucun resampling. La sortie numérique doit être bit-identique à celle du cœur de référence, au point de comparaison défini.

3.4 Transitions

Activation du filtre : intégrateurs remis à zéro, traitement filtré activé. Désactivation : le PSG n'est pas réinitialisé, aucun registre YM modifié, chemin audio original rétabli. Les transitions peuvent produire un clic ; aucun crossfade automatique n'est imposé dans AT2150A.

3.5 Contraintes temporelles

L'extension ne doit pas : ajouter de cycles d'attente aux transactions YM, modifier le fonctionnement du MFP, modifier l'ACIA MIDI, modifier les interruptions historiques, perturber l'arbitrage mémoire.

4. Interface de contrôle AT2150A

4.1 Adresse de base

Fenêtre mémoire indépendante AT2150_BASE. L'adresse absolue reste à déterminer après audit de la carte mémoire Atari ST et du décodage du cœur cible. Aucune adresse n'est considérée comme libre dans cette révision.

4.2 Convention d'accès





Accès 16 bits alignés, ordre big-endian du Motorola 68000.



Les 8 bits faibles portent les données ; les 8 bits hauts sont lus à zéro et ignorés à l'écriture.

4.3 Carte des registres

Tous les registres sont des mots 16 bits alignés sur des offsets pairs, à partir de AT2150_BASE :







Offset



Registre



Accès



Valeur / plage





+0



ID



lecture seule



$50 (identifiant AT2150A, octet faible)





+2



REV



lecture seule



$01 (révision 0.1)





+4



CTRL



lecture/écriture



EN (bit 0), MODE (bits 2:1)





+6



CUTOFF



lecture/écriture



0..127





+8



RESONANCE



lecture/écriture



0..15 (bits 3:0 ; bits 7:4 ignorés et lus à zéro)





+10



STATUS



lecture seule



statut du filtre





+12



VOLUME



lecture/écriture



0..127





+14 et suivants



non définis



—



lectures à zéro, écritures ignorées





ID : $50 en octet faible, octet haut lu à zéro. Un programme détecte la puce en lisant ce registre et en comparant à $50.



REV : numéro de révision du silicium ($01 = révision 0.1).



STATUS : registre de statut (lecture seule). Aucune interruption matérielle générée par l'AT2150A.

4.10 Registre VOLUME

Valeurs autorisées : 0..127 (7 bits, aligné sur un MIDI Control Change ; CC7 « Channel Volume » s'écrit tel quel).

Gain appliqué en sortie du filtre, sur le chemin filtré uniquement :

$$gain(v) = \frac{v}{64}$$





VOLUME = 64 : gain unitaire (valeur par défaut au reset).



VOLUME = 127 : gain ≈ ×1,98, soit environ +6 dB.



VOLUME = 0 : silence.



Valeurs 128..255 : ignorées à l'écriture (registre non modifié).

Justification et limites :





Le filtrage LP atténue l'énergie hors bande, donc le niveau perçu baisse naturellement : une compensation manuelle post-filtre est le mécanisme standard (le SID 6581 dispose d'un master volume en sortie de filtre). Ce gain est appelé « makeup gain ».



Ce réglage est manuel : aucune compensation automatique de gain n'est prévue (section 5.7 inchangée).



Le bypass n'est pas affecté : VOLUME ne s'applique qu'au chemin filtré (CTRL.EN = 1). En bypass, la sortie reste bit-identique au cœur de référence, quel que soit VOLUME.



Plage limitée à ×2 environ pour rester dans la dynamique de Q1.23 (un seul bit entier disponible au-dessus de l'unité) ; toute saturation est gérée par la saturation de sortie définie en 5.6.



À forte résonance et fort volume simultanés, la saturation de sortie est le comportement nominal attendu, documenté et non corrigé.



L'implémentation multiplie la sortie sélectionnée (LP, BP ou HP) par le gain, avec le même arrondi vers zéro en Q1.23 que le reste du chemin DSP. Le gain est capturé à la frontière d'échantillon en même temps que (CUTOFF, RESONANCE).

4.9 Détection logicielle : le cookie jar

Le cookie jar est le mécanisme historique de l'Atari ST pour annoncer du matériel ou des fonctionnalités aux programmes. La table est en RAM, terminée par une entrée nulle, et son adresse est stockée dans la variable système _p_cookies à l'adresse $5A0 (longword ; 0 si le jar n'existe pas, cas des TOS très anciens). Chaque entrée fait 8 octets : un longword identifiant (4 caractères ASCII, conventionnellement préfixé par _) et un longword valeur.

L'AT2150A est annoncée par un cookie dédié :





Identifiant : AT25 (longword $41543235 en big-endian 68000).



Valeur : longword structuré :





bits 31:16 : signature $2150 (garde-fou contre un cookie homonyme déposé par un autre programme).



bits 15:8 : révision du silicium (mise en miroir de REV, ex. $01 pour la 0.1).



bits 7:0 : drapeaux de fonctionnalités (bit 0 : filtre résonant présent ; autres bits réservés, lus à zéro).

Le cookie _SND historique reste inchangé (bit 0 = GI Sound Chip / PSG positionné comme sur un ST historique) : l'AT2150A ne modifie pas les valeurs existantes, elle ajoute son propre cookie.

Rôle matériel vs logiciel

Le cookie jar est une structure en RAM gérée par le TOS : le matériel AT2150A ne peut pas y écrire lui-même et la spécification interdit de modifier le TOS. L'installation du cookie relève donc d'un petit programme résident :





Un utilitaire de détection (AUTO-folder ou TSR, ex. AT2150INS.PRG) démarre sur la machine.



Il sonde la fenêtre MMIO AT2150_BASE (lecture de ID) pour confirmer la présence physique de la puce.



Il lit ID et REV, écrit le cookie AT25 dans le premier emplacement libre du jar (allongé si nécessaire, selon la pratique historique).



Les programmes musicaux détectent ensuite l'extension par le seul cookie, sans accès MMIO risqué.

Sur un ST historique sans AT2150A, l'utilitaire doit se terminer silencieusement sans rien installer : l'absence de réponse à la sonde MMIO (bus error capturé) suffit à conclure.

Séquence de détection recommandée pour un programme 68000





Lire _p_cookies ($5A0) ; si nul, l'extension est considérée absente.



Parcourir le jar jusqu'à l'entrée nulle ; si AT25 est présent et que la signature $2150 de la valeur correspond, l'extension est disponible.



En mode superviseur uniquement, la sonde directe MMIO (lecture ID == $50) peut servir de confirmation secondaire, protégée par un gestionnaire de bus error au cas où la puce serait absente. Un accès à une adresse non décodée sur un vrai ST déclenche en effet un bus error : la sonde directe ne doit jamais être faite sans protection.

Sur STonSynth (émulation)

STonSynth, n'ayant pas de TOS, peut soit installer le cookie dans sa RAM simulée avant l'exécution du programme 68000, soit laisser l'utilitaire de détection fonctionner tel quel, ce qui valide la même séquence logicielle que sur la cible matérielle. Les deux chemins doivent produire le même comportement observable.

Test de conformité associé (T10)





Sans extension, sur cœur historique pur (YM2149 seul) : le même binaire de détection doit s'exécuter sans crash, sans écrire de cookie, sans modifier aucun registre et sans altérer le son ; tout comportement du ST historique reste inchangé (non-régression).



Avec extension : le cookie AT25 est présent, avec signature et révision correctes, et _SND est inchangé.



Le même binaire de détection doit fonctionner à l'identique sur STonSynth, sur la cible matérielle et sur un cœur Atari ST historique sans AT2150A.

4.4 Registre CTRL





Bit 0 : EN (activation du filtre).



Bits 1-2 : MODE (00 = LP, 01 = BP, 10 = HP ; 11 réservé).



Le changement de mode ne remet pas les intégrateurs à zéro.



Bits réservés ignorés à l'écriture et lus à zéro.

4.8 Registres non définis

Les lectures retournent zéro, les écritures sont ignorées. Aucun alias volontaire, aucun effet collatéral. Les accès non alignés relèvent du comportement normal du Motorola 68000.

5. Spécification DSP

5.1 Domaine numérique

Fs = 48000 Hz (cible de conception). Signal mono, signé, normalisé ±1, converti en interne sur 24 bits (Q1.23). Le convertisseur d'entrée adapte le signal historique du YM2149 ; le convertisseur de sortie restitue le format natif de la chaîne audio cible. Le bypass contourne intégralement ces conversions. Si la cadence native du cœur cible impose une conversion trop coûteuse, la révision 0.2 devra définir une cadence commune et régénérer les vecteurs de référence.

5.2 Mapping de CUTOFF

$f_c(c) = 40 \times \left(\frac{12000}{40}\right)^{c/127}$, avec $c \in [0,127]$.





CUTOFF = 0 : 40 Hz.



CUTOFF = 127 : 12 000 Hz.



Progression logarithmique.

La plage 0..127 correspond exactement à la résolution d'un message MIDI Control Change (7 bits) : une valeur CC peut être écrite telle quelle dans CUTOFF, sans conversion. Les valeurs 128..255 sont ignorées à l'écriture (le registre n'est pas modifié).

5.3 Mapping de RESONANCE

$Q(r) = 0.5 + 3.5 \times \frac{r}{15}$, avec $r \in [0,15]$.





RESONANCE = 0 : Q = 0,5.



RESONANCE = 15 : Q = 4.

La couche MIDI recommandée convertit un CC 7 bits par décalage à droite de 3 bits (valeur >> 3), donnant 0..15.





RESONANCE = 15 : Q = 4.

5.4 Coefficients

Coefficients déterministes : pré-calculés dans une LUT ou calculés à l'initialisation. Aucune fonction trigonométrique ou division dans le chemin audio temps réel du FPGA.

5.5 Algorithme SVF TPT (State Variable Filter, transformation trapézoïdale)

Pour chaque échantillon :

$$g = \tan\left(\frac{\pi f_c}{F_s}\right), \quad k = \frac{1}{Q}, \quad a_1 = \frac{1}{1+g(g+k)}, \quad a_2 = g,a_1, \quad a_3 = g,a_2$$

Calcul des états :

$$v_3 = x - ic2eq, \quad v_1 = a_1,ic1eq + a_2,v_3, \quad v_2 = ic2eq + a_2,ic1eq + a_3,v_3$$

Mise à jour :

$$ic1eq = 2v_1 - ic1eq, \quad ic2eq = 2v_2 - ic2eq$$

Sorties :

$$LP = v_2, \quad BP = v_1, \quad HP = x - k,v_1 - v_2$$

Une seule sortie est sélectionnée par MODE.

5.6 Précision numérique





Arrondi vers zéro après les produits ramenés en Q1.23.



Saturation à la plage Q1.23 après les mises à jour d'état.



Saturation à la sortie.



L'ordre exact des opérations doit être défini par le modèle logiciel de référence.



Les optimisations FPGA devront produire les mêmes vecteurs PCM ou respecter une tolérance explicitement approuvée.

5.7 Stabilité

L'implémentation doit éviter les débordements arithmétiques, borner les états internes, contrôler les saturations, rester stable aux valeurs extrêmes de cutoff et de résonance. Le niveau d'entrée doit être calibré pour éviter une saturation permanente à forte résonance. Aucune compensation automatique de gain n'est prévue ; la compensation est manuelle via le registre VOLUME (section 4.10).

5.8 Mise à jour des paramètres

Les écritures doivent devenir visibles au plus tard au prochain échantillon audio après synchronisation entre domaines d'horloge. Le couple (CUTOFF, RESONANCE) doit être capturé atomiquement à la frontière d'échantillon. Le changement de mode ne remet pas les intégrateurs à zéro. Le lissage des paramètres n'est pas obligatoire.

6. Contrat d'implémentation STonSynth / FPGA

6.1 Organisation logicielle recommandée

Séparer :





Les définitions des registres.



Le modèle DSP de référence.



La génération des coefficients.



L'adaptateur STonSynth.



L'adaptateur FPGA.



Les tests de conformité.

Le programme Motorola 68000 doit rester indépendant de SDL2. Il utilise uniquement les registres matériels, les constantes de contrôle et une détection facultative de l'extension.

7. Tests d'acceptation

7.1 Test de rétrocompatibilité obligatoire

Exécuter un programme Atari ST historique utilisant exclusivement le YM2149. Comparer : écritures de registres, enveloppes, événements temporels, GPIO, flux audio numérique. Comparaison entre le cœur de référence non modifié et le cœur AT2150A avec filtre désactivé. Toute divergence est une non-conformité.

8. Séquence d'implémentation

M0 — baseline : identifier le commit exact du cœur cible, la version Quartus, capturer les ressources FPGA utilisées, une référence audio YM2149, le TOS et les programmes de test. Livrable : baseline reproductible.

M1 — interface AT2150A : dans STonSynth, registres ID, REV, CTRL, bypass, détection facultative. Valider T01 à T03. Aucun filtre DSP à ce stade.

M2 — modèle DSP de référence : SVF TPT, arithmétique fixe, LUT de coefficients, modes LP/BP/HP, tests de stabilité, golden vectors PCM. Valider T04, T05 et T08 côté logiciel.

M3 — implémentation FPGA : intégrer le filtre dans le cœur cible historique, conserver la vidéo. Vérifier : décodage MMIO, synchronisation des registres, timing, audio, rétrocompatibilité, consommation des ressources. Valider T01 à T09 sur la cible réelle.

M4 — évolution headless : seulement après validation de M3. Étudier les dépendances vidéo, retirer progressivement les composants inutiles, mesurer les économies FPGA, conserver les mécanismes de bus nécessaires, vérifier les régressions après chaque suppression. Chaque modification doit être isolée et réversible.

9. Points ouverts bloquants

Les points suivants doivent être résolus avant de figer le RTL définitif, par inspection et mesure, jamais par hypothèse :





Adresse MMIO de l'extension (audit du décodage du cœur).



Cadence et format audio exacts du chemin YM2149 du cœur cible.



Point d'insertion du filtre dans le HDL.



Format de sortie audio natif de la chaîne cible.



Ressources FPGA disponibles après baseline.

10. Références techniques





R1. Cœur Atari ST historique de référence : https://github.com/mist-devel/mist-board/tree/master/cores/mist



R2. Yamaha YM2149 : https://map.grauw.nl/resources/sound/yamaha_ym2149.pdf



R3. Architecture du filtre SID : https://sprites.org/reference/platforms/c64/audio/



R4. Microchip AY8930 : https://www.ym2149.com/ay8930.pdf



R5. SVF TPT : formulation mathématique proposée pour l'AT2150A. Le modèle exécutable et les vecteurs de référence seront produits pendant M2.

Instructions à l'agent d'implémentation

Mission : implémenter progressivement l'AT2150A conformément à cette spécification.

Contraintes impératives :





Ne pas modifier le comportement historique du YM2149.



Ne pas modifier les adresses de ses registres.



Ne pas introduire de régression sur les programmes Atari ST existants.



Ne pas supposer une adresse MMIO disponible.



Ne pas supposer la cadence audio de la cible.



Ne pas supprimer les composants graphiques avant validation du filtre.



Ne pas ajouter de fonctionnalités AT2150B.



Ne pas modifier simultanément l'émulateur et le FPGA sans référence de comparaison.



Conserver des tests reproductibles.



Documenter toute divergence entre la spécification et l'implémentation.

Méthode attendue, dans cet ordre :





Inspecter les sources existantes.



Identifier les contraintes matérielles réelles.



Qualifier les points ouverts.



Proposer un plan d'implémentation.



Faire valider les décisions bloquantes.



Implémenter une étape à la fois.



Exécuter les tests correspondants.



Documenter les résultats.

Ne pas commencer directement par modifier le HDL.

Critère de réussite final : l'AT2150A est conforme lorsque :





Un programme Atari ST historique fonctionne sans modification.



Le bypass restitue exactement le signal numérique historique.



Les registres de l'extension sont accessibles sans interférence.



Les trois modes de filtrage fonctionnent.



Le filtre reste stable aux valeurs extrêmes.



STonSynth et la cible matérielle produisent des résultats conformes aux mêmes vecteurs de référence.



La consommation FPGA est mesurée et documentée.


