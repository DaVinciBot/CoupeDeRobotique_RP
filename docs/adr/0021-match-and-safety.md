# ADR 0021 — Gestion du match et sûreté

- **Statut** : proposé ; amende l'[ADR 0007](0007-match-state-machine.md) (BAU toléré en `ARMED` ; « Recaler » pendant un recalage l'arrête), l'[ADR 0014](0014-motion-plan-navigator.md) (`recalibrate` contrôle la pose au contact) et l'[ADR 0019](0019-endgame.md) (le minuteur n'attend pas l'annulation de la stratégie) ; complète l'[ADR 0006](0006-edition-interface.md) (`Edition.calibration`), l'[ADR 0010](0010-clock-watch-motion-port.md) (`MotionPort.set_control_params`) et l'[ADR 0011](0011-ports-and-fake-hardware.md) (`ActuatorPort.heartbeat` et `link_ok`)
- **Date** : 2026-12-19
- **Cases** : [TODO 8.1, 8.2 et 8.3](../TODO.md#8-brain--match-et-sûreté)

## Contexte

La machine à états (ADR 0007), la stratégie (ADR 0017) et la fin de match (ADR 0019) existent, mais rien ne les tient ensemble. Restaient ouverts :

- qui coupe tout à 100 s, et dans quel ordre, même si la stratégie ne rend pas la main (RG H.3) ;
- ce que surveille le brain, à partir de quand, et avec quelle réaction ;
- ce que devient un BAU pressé entre la préparation et le départ, que le règlement tolère pour économiser la batterie (RG H.1) ;
- comment recaler contre deux bordures quand la zone de départ n'en touche qu'une ;
- s'il faut vérifier la pose au contact avant de la garder (TODO 8.1).

## Décision

### `run_brain(ports, safety, match, services)` — `app/main.py`

Un seul `TaskGroup`, **à plat** : le `SafetyMonitor` d'abord, puis les autres boucles (`services` : l'évitement aujourd'hui, le remplissage du monde et la télémétrie avec 9.2), puis le `MatchManager`, qui crée ses tâches dans ce même groupe.

À plat, parce qu'un groupe imbriqué attend ses tâches annulées avant de laisser remonter l'erreur : une action qui avale son annulation retarderait l'arrêt d'autant. Ici, la première exception réveille le corps du groupe, dont le `finally` appelle `halt` **avant** que le groupe n'attende qui que ce soit.

- Chaque tâche passe par `MatchManager.guard` : une exception donne `FAULT` avec sa raison, puis l'arrêt, puis remonte, et le processus finit (architecture, section 11.2). Après `FINISHED` ou `FAULT`, l'arrêt est déjà donné : elle est seulement journalisée, et le brain continue d'afficher le résultat.
- `SIGTERM` et `SIGINT` donnent le même arrêt, et une sortie normale.
- Une tâche qui ne finit jamais garde le processus en vie, robot arrêté : au superviseur de le tuer.

### `halt(motion, actuators)` — `services/safety.py`

`stop(URGENT)`, puis `release_all(final=True)` même si le premier échoue. C'est le seul chemin d'arrêt définitif : minuteur de fin, panne, sortie du brain.

### `SafetyMonitor` — `services/safety.py`

Une boucle qui contrôle à chaque statut de la carte moteur, et au moins toutes les `safety.heartbeat_period_s` (20 Hz). À chaque statut, parce qu'une panne montrée par un seul statut, remplacé avant le prochain réveil, passerait inaperçue. À chaque période, elle **contrôle d'abord et envoie les heartbeats ensuite**, aux deux cartes. Dans l'autre ordre, une boucle restée bloquée plus de 200 ms effacerait au réveil le `HEARTBEAT_LOST` de la Teensy, qui accepterait de nouveau un `MOVE` avant l'arrêt.

| Panne | Détection |
| --- | --- |
| Boucle asyncio bloquée | Réveil en retard de plus de `max_loop_lag_s` (0,1 s) |
| Port série en erreur | `MotionPort.link_ok()` |
| Teensy muette | Aucun nouveau statut depuis `status_timeout_s` (0,3 s) |
| Teensy redémarrée | `boot_id` changé, ou réglages perdus |
| Heartbeat perdu | `heartbeat_lost` dans le statut |
| BAU | `emergency_stop` dans le statut, sauf en `ARMED` |

- **Réaction unique** : `MatchManager.fault(raison)`, qui change l'état et annule les tâches du match sans rien attendre, puis `halt`. La première raison reste, et rien ne relance un match.
- **De `READY` à `ENDING` seulement.** En `INIT`, rien ne peut bouger, et une Teensy qui vient de démarrer signale normalement un heartbeat perdu. Après `FINISHED` ou `FAULT`, l'arrêt est déjà donné.
- **Heartbeats dans tous les états**, `FAULT` et `FINISHED` compris : sans eux, la carte adoucirait un arrêt urgent (ADR 0010).
- **Le brain reste en vie en `FAULT`** quand la panne vient du matériel, pour afficher la raison. Seule une exception le termine.
- **Carte actionneurs perdue**, port en erreur ou carte muette (`ActuatorPort.link_ok()`) : pas de `FAULT` en match. Ses commandes échouent et les actions sont abandonnées (architecture, section 6.1). Elle empêche d'armer.

### BAU en `ARMED`

Le robot **reste armé** et le signale dans son statut. Le règlement le tolère (RG H.1), et un `FAULT` obligerait à relancer et recaler un robot qui n'a plus le droit de bouger. C'est sans danger d'après l'[ADR 0003](0003-motion-protocol.md) : au réarmement, rien ne bouge sans nouveau `MOVE`, et l'odométrie continue de compter.

- Tirette retirée BAU encore enfoncé → `FAULT`.
- « Désarmer » est refusé tant que le BAU est enfoncé : `READY` mènerait aussitôt à `FAULT`.
- En `INIT`, le BAU est attendu comme un check. Partout ailleurs : `FAULT`.

### `MatchManager` — `services/match_manager.py`

`run(tasks)` fait l'`INIT`. L'opérateur passe par `request(CALIBRATE | ARM | DISARM)`, synchrone, qui rend `None` ou un `Refused` avec la raison (le bus le branchera en section 10). `status()` publie l'état, les raisons et `t0`.

**`INIT`.** Attend la carte moteur, la carte actionneurs et le lidar. Envoie les 17 réglages (`MotionPort.set_control_params`), puis n'accepte qu'un statut reçu **après** cet envoi, réglé, sans heartbeat perdu ni BAU. Sans cela, relancer le brain sans redémarrer la Teensy, qui garde ses réglages et signale un heartbeat perdu, mènerait droit au `FAULT`. Il renvoie les réglages tant que ce n'est pas bon, et affiche ce qui manque. Des réglages envoyés dans un port encore fermé sont perdus, alors que cette même carte se dit réglée avec les anciens : ils ne comptent pas, et repartent une fois le lien ouvert.

**Matériel non réel.** En profil `match`, tout sous-système simulé **ou désactivé** est refusé, sauf le calcul déporté (architecture, section 4.5) : un lidar désactivé ne voit aucun obstacle, et le robot jouerait sans évitement (RG H.4). Le choix est fixé au lancement : `FAULT` dès l'`INIT`.

**`CALIBRATE`** oublie la pose recalée et lance le recalage. Pendant un recalage, il l'**arrête** seulement : le recalage donne au robot la pose de sa place de départ, et le relancer aussitôt ferait rouler, sur une pose fausse, un robot qui n'y est plus. L'opérateur le replace, puis redemande.

**`ARM`** est refusé avec toutes les raisons à la fois (`domain/readiness.py`) : cartes, lidar, pose recalée, côté de la stratégie, tirette, tension, BAU, matériel non réel, et réserve de fin plus courte que la marge d'arrêt. En profil `match`, un capteur absent (`vbat_missing`, `estop_sensor_missing`) refuse aussi. Le côté est donné au lancement (9.2) : il est toujours choisi, et le check compare celui de la stratégie. L'attente de la tirette commence avant que `request` rende la main : aucun front n'est perdu, et aucun front d'avant ne compte (RG F.6).

**Tirette.** `MatchClock` part de l'heure du front (RG H.2), puis quatre tâches séparées :

1. le minuteur de fin, créé en premier ;
2. `Endgame.run(executor.run(match), match)` ;
3. `END_BUDGET` quand `returning` passe à vrai ;
4. `MatchStarted` envoyé trois fois au calcul déporté, l'UDP pouvant en perdre.

**Minuteur de fin.** À 100 s moins `match.hard_stop_margin_s` : annuler la stratégie sans l'attendre, passer en `FINISHED`, `halt`. Il ne dépend de rien d'autre que de la `Clock`.

### Écart avec l'ADR 0019 : ne pas attendre l'annulation

L'ADR 0019 voulait la stratégie annulée **et terminée** avant `stop(URGENT)`. Une action qui avale son annulation, ou qui tarde à se nettoyer, retarderait alors l'arrêt au-delà de 100 s (−50 points, RG H.4). Ne pas attendre est sûr : les deux ports se verrouillent avant leur premier `await` (ADR 0010, ADR 0011), donc plus aucune commande de la stratégie ne passe. Celle qui essaie reçoit une `RuntimeError`, seulement journalisée une fois le match fini.

### Recalage — `services/calibration.py`

1. `Navigator.set_pose` à la première étape de la stratégie, où le robot a été posé à la main. Elle attend un **nouveau** statut immobile : après un mouvement annulé, le dernier statut peut encore dire `STOPPED` alors que le robot freine (ADR 0011).
2. Pour chaque contact de l'édition : aller au point d'approche, puis pousser (`recalibrate`).
3. Retour à la première étape, donc entièrement dans la zone de départ (RJ D.3.b).

- **Le parcours est dans l'édition** (`calibration.json`, `Edition.calibration(side)`), écrit pour un côté et mis en miroir pour l'autre. En 2027, la salle du trône ne touche que la bordure x = 3000 : le robot en sort pour toucher la bordure côté public, à l'opposé du Graal.
- **Contrôle au contact.** `recalibrate(border, max_error, deadline)` pousse au plus jusqu'à la bordure vue par l'odométrie, plus `max_error`, puis compare la pose de l'odométrie à celle que donnerait la bordure. Au-delà de `calibration.max_error_mm`, ou si la poussée dépassait le recul permis, il rend `MOTION_FAULT` sans toucher à la pose : rien n'est vu derrière le robot, et un contact contre autre chose fausserait tout le match.
- **Recalage d'abord, Graal et PAMI ensuite.** Contre la bordure côté public, le robot passe dans notre écurie (x 2800 à 3000, y 0 à 300), où les PAMI sont déposés pendant la préparation (RJ E.4.b). Avec le rayon provisoire de 212 mm, aucune approche n'évite à la fois l'écurie et les éléments voisins : à revoir avec la vraie largeur du robot.
- Un recalage raté laisse en `CALIBRATING`, avec la raison. L'opérateur replace le robot et relance.

### Réglages (`config/robot.json`)

| Section | Champs |
| --- | --- |
| `match` | `hard_stop_margin_s` et `vbat_min_v`, provisoires |
| `safety` | `heartbeat_period_s`, `status_timeout_s`, `max_loop_lag_s` (architecture, sections 6.1 et 11.2) |
| `calibration` | `speed_mps` et `max_error_mm`, provisoires ; `timeout_s` |

Les 16 autres réglages de la carte moteur n'y sont pas : seules des valeurs de simulation existent, et elles partiraient au vrai robot en profil `test`. La section `control` les recevra avec 9.1.

## Alternatives écartées

- **Le minuteur de fin avec `until`** : il annule puis attend la tâche, exactement ce que le minuteur doit éviter.
- **Une tâche par contrôle de sûreté** : plus de tâches à surveiller, et des réactions qui se croisent. Une boucle à 20 Hz suffit pour des seuils de 100 ms et plus.
- **`FAULT` pour tout BAU** (ADR 0007) : sûr, mais un geste toléré par le règlement ferait perdre le match.
- **Armer avec des checks en alerte** : un check rouge que l'on peut ignorer le sera un jour de match.
- **Recaler contre une seule bordure** : l'autre coordonnée garderait l'erreur de la pose à la main.
- **Deux contacts écrits dans le socle** : ils dépendent de la zone de départ de l'année.

## Conséquences

- 9.1 lit le profil, le mode de chaque sous-système et les 17 réglages dans la config. `MAX_ACCEL` et la décélération de la zone de sécurité viennent de la même valeur, `control.max_accel_mps2`.
- 9.2 construit les services et appelle `run_brain`. Il refuse au lancement une réserve de fin trop courte ; l'armement la refuse aussi.
- 12.2 et 15.1 : les adaptateurs réels suivent les nouvelles méthodes des ports. Les tests de contrat du `MotionPort` les couvrent. `set_control_params` et `ControlSettings` portent les noms de la branche `feat/teensy-virtuelle`, dont l'ADR 0020 décrit l'adaptateur de la Teensy moteur. Cet adaptateur refuse `reset_pose` (`RuntimeError`) tant qu'un statut n'a pas montré la fin du mouvement annulé, même si la carte n'a jamais reçu ce mouvement : `Navigator.set_pose` mènerait alors au `FAULT`, à traiter en 15.1.
- À valider sur le matériel :
  - marge d'arrêt, face à la durée réelle d'un `stop(URGENT)` ;
  - seuil de batterie ;
  - durée du recalage, erreur au contact, `PUSH_VOLTAGE` ;
  - Graal et PAMI posés après le recalage, jamais avant ;
  - pire retard de la boucle asyncio sur la Pi, face au seuil de 0,1 s ;
  - état des actionneurs après un BAU relâché en `ARMED` ;
  - réception de nouveaux réglages par une carte déjà réglée : `configured` ne la prouve pas.
