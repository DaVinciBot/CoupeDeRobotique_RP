# ADR 0022 — Une Teensy pendant la transition, deux à terme

- **Statut** : proposé ; précise l'architecture (sections 3, 6.1, 6.2 et 14.1), qui prévoit déjà deux cartes, pour la période où le robot n'en a qu'une ; amende l'[ADR 0001](0001-repository-layout.md) (un troisième projet PlatformIO, `firmware/teensy_combined/`)
- **Date** : 2026-12-19
- **Cases** : [TODO 1.1](../TODO.md#11-arborescence), [1.4](../TODO.md#14-ci--githubworkflowsciyml), [9.1](../TODO.md#91-configuration--appconfigpy-configrobotjson), [12.2](../TODO.md#122-contrat-brain--teensy-actionneurs--adr-dans-docsadr), [12.3](../TODO.md#123-usb_com-v2-c-et-python), [13](../TODO.md#13-firmware-teensy-moteur--firmwareteensy_motor), [14](../TODO.md#14-firmware-teensy-actionneurs--firmwareteensy_actuators), [15.1](../TODO.md#151-teensy-moteur--adaptersteensymotionpy), [15.2](../TODO.md#152-teensy-actionneurs--adaptersteensyactuatorspy), [15.5](../TODO.md#155-passage-à-deux-teensy) et [20](../TODO.md#20-déploiement-sur-la-pi--deploy)

## Contexte

L'architecture prévoit deux Teensy 4.1 : une pour la base roulante, une pour les actionneurs (sections 3 et 6.1, `/dev/dvb-motor` et `/dev/dvb-act`). La carte logique V3, déjà commandée, n'a qu'un emplacement Teensy (U1). Toute la base roulante et tous les actionneurs y arrivent (relevé des Gerbers, à confirmer sur le schéma par l'élec) :

| Fonction | Broches de U1 |
| --- | --- |
| Codeurs gauche A / B, droit A / B | 30 / 31, 2 / 3 |
| PWM gauche / droite, DIR gauche / droite | 6 / 9, 10 / 11 |
| Activation des drivers (`MOT_EN`) ; `FAULT` gauche / droite ; `ISENSE` gauche / droite | 12 ; 20 / 21 ; 38 / 39 |
| Pas-à-pas 1 (STEP / DIR), 2 (STEP / DIR), activation commune | 22 / 23, 24 / 25, 26 |
| ESC 1 / 2, servo 9g, bus des servos STS | 4 / 33, 0, 1 (TX1) |
| Fins de course 1 à 4 | 27, 28, 29, 32 |
| Mesure du BAU, de V_bat | 41, 40 |
| Tirette, couleur, bouton | 5, 34, 35 |
| I2C, UART de debug, réserve | 18 / 19, 7 / 8, 13 à 17, 36, 37 |

On ne veut ni bloquer l'info en attendant de nouvelles cartes, ni jeter la V3.

## Décision

**La cible reste deux Teensy.** On y va en deux temps :

1. **Dès maintenant, côté info** : le code tourne sur une seule Teensy (carte V3), mais il est écrit comme s'il y en avait deux, en suivant les règles ci-dessous.
2. **En parallèle, côté élec** : ajustement du shield moteur et conception d'un shield pour la Teensy actionneurs.
3. **Quand les shields sont prêts** : passage à deux Teensy (case 15.5). Si les règles sont tenues, c'est environ une journée côté info.

### Règles du firmware

- **Deux bibliothèques sans état partagé** : `motion_control` (dans `firmware/teensy_motor/lib/`) et `actuators` (dans `firmware/teensy_actuators/lib/`). Chaque `main` ne fait que les assembler et leur distribuer les messages reçus.
- **Aucun appel direct entre le moteur et les actionneurs.** Toute information croisée passe par le brain : fin de course pendant un calage, BAU, V_bat, arrêt à 100 s.
- **Trois firmwares compilés en CI** : combiné (celui de la carte V3, dans `firmware/teensy_combined/`), moteur seul (`firmware/teensy_motor/`), actionneurs seuls (`firmware/teensy_actuators/`). Si l'un des trois ne compile plus, la PR ne passe pas. On en fait trois projets PlatformIO plutôt que trois environnements d'un même projet : le job `firmware` lance déjà `pio run -e teensy41` et `pio test -e native` dans chaque `firmware/*/`, donc il les prend sans modification, et la règle « un projet par carte » de l'ADR 0001 reste vraie après le passage à deux cartes.
- **Actionneurs non bloquants** : aucun `delay()`, pas-à-pas générés par timer, lectures du bus STS avec un timeout court, rien qui bloque `loop()` plus de quelques millisecondes. Sur la carte combinée, un blocage de plus de 200 ms ferait perdre le heartbeat à la base roulante.
- **Chaque module gère son heartbeat et son arrêt de sécurité comme s'il était seul sur sa carte.** Sur la carte combinée, le `main` transmet chaque `HEARTBEAT` (125, commun aux deux cartes, section 6.2) aux deux modules. Le brain envoie un heartbeat par port (ADR 0021), donc deux trames par période sur le lien partagé ; il ne compare pas le compteur renvoyé dans `MOTION_STATUS`, qui peut venir de l'une ou de l'autre.
- **Broches et timers déclarés par module** : un fichier de config moteur, un fichier de config actionneurs, aucune ressource partagée. *Ajout, à confirmer :* le test `native` du firmware combiné vérifie qu'aucune broche ni aucun timer n'est déclaré par les deux modules.
- *Ajout, à confirmer :* **des ID propres à chaque module, et des ID communs routés par le lien.** Les ID des messages actionneurs (case 12.2) ne reprennent aucun ID propre au moteur (ADR 0003) : l'ID dit alors à quel module, ou à quel port, va un message. Restent les ID communs aux deux cartes (section 6.2, ADR 0003) :
  - `HEARTBEAT` (125) : transmis aux deux modules ;
  - `RESET_TEENSY` (126) : redémarre toute la carte combinée, donc la base roulante aussi (`boot_id` changé, `FAULT` définitif) ; sur cette carte, seul l'adaptateur moteur l'envoie ;
  - `NACK` (127), `PRINT` (254), `UNKNOWN_MSG_TYPE` (255) : traités par la couche lien, commune aux deux ports. Elle reprend les règles de l'ADR 0020 (branche `feat/teensy-virtuelle`) : à la réception d'un `NACK`, le dernier message envoyé sur le lien repart une fois, quel que soit le port ; un `NACK` n'est jamais retenu comme dernier message ; **le dernier `STOP` moteur repart aussi**, tant qu'aucun `MOVE` ne l'a suivi, sinon un `STOP` abîmé suivi d'un heartbeat serait perdu et le robot continuerait de rouler. La limite de l'ADR 0020 s'élargit : un `MOVE`, un `RESET_POSE`, un réglage ou une commande d'actionneur abîmé est perdu si un autre message part avant le `NACK`, et sur le lien partagé il en part plus (deux heartbeats par période, les commandes des actionneurs). Côté Teensy, c'est le `main` qui renvoie le dernier message de la carte.

Les deux règles marquées *Ajout* ne sont pas dans le message de l'équipe : elles découlent du lien partagé et sont à confirmer à la relecture.

### Règles du brain

- **On garde les deux ports**, `MotionPort` et `ActuatorPort`. Le lien série est **injecté** dans les adaptateurs (15.1, 15.2) : aujourd'hui les deux ports partagent le même, demain chacun aura le sien. Seul `app/` décide, d'après la config, s'il ouvre un lien ou deux.
- **`config/robot.json` contient deux numéros de série dès maintenant**, identiques tant qu'il n'y a qu'une carte. Deux numéros identiques veulent dire un seul lien ouvert, partagé par les deux ports.
- **La perte du lien actionneurs reste traitée à part** (posture par défaut, actions abandonnées, ADR 0021), même si aujourd'hui les deux liens tombent ensemble.
- **La Teensy virtuelle suit le même découpage** : le module moteur et le module actionneurs, sur un même pseudo-terminal en mode combiné, sur deux en mode séparé.

## Raisons

- **Isolation des pannes.** Si le code actionneurs plante, la Teensy moteur continue de tourner : on garde la pose et l'évitement. Avec une seule carte, un plantage côté actionneurs redémarre tout, le `boot_id` change, la pose est perdue et le match est fini (`FAULT` définitif, section 11.2).
- **Un asservissement jamais perturbé.** Les pas-à-pas, les servos et le bus STS ne peuvent pas ajouter de retard ni de gigue à la boucle de la base roulante.
- **Travail en parallèle.** Deux firmwares, deux sous-équipes : chacune flashe et teste sa carte sans bloquer l'autre.
- **Plus de marge matérielle.** Plus de broches et de timers libres, donc de la place pour les pompes, les électrovannes et les futurs actionneurs. La V3 n'a aucune sortie de puissance pour les pompes et électrovannes.
- **Un debug plus simple.** Un problème se situe tout de suite d'un côté ou de l'autre.
- **Passation.** D'une année à l'autre, on refait le shield actionneurs, pas le shield moteur, qui reste isolé et éprouvé.

## Alternatives écartées

- **Une seule Teensy pour de bon.** Faisable : la V3 est câblée pour, la charge CPU est faible, et le watchdog comme l'arrêt à 100 s deviendraient un seul mécanisme. Écartée pour les raisons ci-dessus, la première surtout.
- **Attendre les nouveaux shields avant de coder les firmwares.** Bloque l'info pendant des semaines, et la V3 commandée ne servirait à rien.
- **Coder dès maintenant deux firmwares sans firmware combiné.** Rien ne tournerait sur la seule carte disponible.
- **Trois environnements dans `firmware/teensy_motor/platformio.ini`** au lieu de trois projets. Le projet moteur dépendrait du code actionneurs, et le job CI, qui ne lance que `teensy41` et `native` par dossier, serait à modifier.

## Conséquences

- 1.1 et la CI : le firmware actionneurs va dans `firmware/teensy_actuators/`, le firmware combiné dans `firmware/teensy_combined/`. Le job `firmware` les prend sans modification.
- 9.1 : deux numéros de série dans la config.
- 12.2 et 12.3 : ID des messages actionneurs disjoints des ID propres au moteur ; un lien partagé route chaque message reçu vers son port par son ID, et traite lui-même les ID communs.
- 13 et 14 : les règles du firmware ci-dessus deviennent des cases. Les broches de `firmware/teensy_motor/include/config.h` (branche `feat/asservissement-v1`) ne sont pas celles de la V3, et `MOT_EN` n'y est pas piloté. Sur la V3, `MOT_EN` est tiré à la masse par une résistance : si les drivers s'activent au niveau haut (à confirmer par l'élec), ils restent désactivés tant que le firmware ne le pilote pas.
- 13.5 : la Teensy virtuelle (ADR 0016, branche `feat/teensy-virtuelle`) gagne le module actionneurs et le mode combiné.
- 15.1 et 15.2 : les adaptateurs reçoivent leur lien ; l'adaptateur moteur de l'ADR 0020 ouvre aujourd'hui son propre port série.
- 20 : les règles udev créent `/dev/dvb-motor` et `/dev/dvb-act` ; tant qu'il n'y a qu'une carte, les deux désignent la même.
- Ce qui ne change pas : les deux ports, l'ADR 0021, les invariants de sûreté. La carte qui porte le moteur s'arrête seule après 200 ms sans heartbeat, qu'elle porte aussi les actionneurs ou non.
- Passage à deux Teensy (15.5) : flasher les deux firmwares séparés, mettre les deux numéros de série dans la config et les règles udev, rejouer les tests de contrat sur la Teensy virtuelle en mode séparé, puis sur table.
- À valider côté élec (« Points à valider » de la TODO) :
  - niveau du bus STS, branché sans adaptation visible sur la broche 1, alors que la Teensy 4.1 ne tolère pas le 5 V ;
  - tirette, couleur et bouton arrivent sur la Teensy de la V3, alors que l'architecture lit la tirette sur un GPIO de la Pi (section 6.2) ;
  - répartition des signaux entre les deux futurs shields (BAU, V_bat, tirette, fins de course), et sorties pour les pompes et électrovannes ;
  - capacité de la V3 (2 pas-à-pas, 2 ESC, 1 bus STS, 1 servo 9g, 4 fins de course) face à la liste réelle des actionneurs ;
  - délai des nouveaux shields.
