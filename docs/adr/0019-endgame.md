# ADR 0019 — Fin de match

- **Statut** : proposé ; s'écarte de l'[architecture, section 9.2](../ARCHITECTURE%20RP%202027.md#92-ce-que-fixe-la-stratégie-ce-que-décide-le-code) et de la TODO 7.4 sur le moment du lâcher ; complète l'[ADR 0014](0014-motion-plan-navigator.md) (`Navigator.path_to`) ; amendé par l'[ADR 0020](0020-match-and-safety.md) (le minuteur de fin n'attend pas l'annulation de la stratégie)
- **Date** : 2026-12-06
- **Cases** : [TODO 7.4](../TODO.md#74-fin-de-match--servicesendgamepy)

## Contexte

À la fin du match, le robot doit être arrêté dans sa salle du trône, entièrement dedans pour 10 points au lieu de 5 (RJ E.3.c), et plus rien ne doit être tenu par un actionneur (RJ E.2.b). La section 9.2 de l'architecture prévoit qu'il quitte la stratégie « dès que le temps restant atteint le temps de retour estimé + `end_reserve_s` », lâche tout, puis rentre. Restaient ouverts :

- comment estimer le temps de retour, et avec quels adversaires ;
- quand regarder l'estimation, et comment le déclenchement tient compte de cette cadence ;
- que faire si la pose de fin est prise, ou s'il n'y a pas de chemin ;
- à quel moment lâcher les éléments ;
- ce que le `MatchManager` (8.1) et le `SafetyMonitor` (8.2) peuvent attendre de la fin de match.

## Décision

### Domaine (`domain/endgame.py`)

- `EndgameSettings(speed, accel, angular_speed, tolerance, period)`.
- `return_time(path, heading, settings)` ajoute à `Path.estimated_duration` la rotation vers la première ligne, que l'[ADR 0013](0013-navmap-planner.md) ne compte pas.
- `end_poses(zones, radius)` garde, dans l'ordre, les `robot_poses` des zones de fin où un disque de `radius` tient entièrement. `radius` est le rayon du robot plus la tolérance de la pose de fin : arrivé n'importe où dans cette tolérance, le robot est entièrement dans la zone.

### Réglages (`config/robot.json`, section `endgame`)

`speed_mps`, `angular_speed_dps`, `tolerance_mm` et `period_s`, tous dans `provisional`. L'accélération est `control.max_accel_mps2`, la seule valeur de la carte moteur ([ADR 0010](0010-clock-watch-motion-port.md)), comme pour l'évitement.

### Le chemin du retour : `Navigator.path_to(start, goal)`

C'est le chemin sur la carte du moment, avec les zones interdites des règles, **sans les adversaires**. Un adversaire bouge : avec lui, l'estimation sauterait d'une période à l'autre, et un adversaire garé sur le chemin couperait la stratégie trop tôt. Les détours et les attentes de l'évitement sont couverts par `end_reserve_s`. L'ADR 0014 annonçait une propriété ; c'est une méthode, pour garder une seule mise à jour du planificateur.

### Service (`services/endgame.py`)

`Endgame(navigator, actuators, motion_status, clock, rules, side, geometry, settings, stow, reserve)`.

- `stow` donne la position rentrée de chaque actionneur, et `reserve` est `end_reserve_s` de la stratégie.
- `status()` publie un `Watch[EndgameStatus(return_time, returning)]`.
- Sans aucune pose de fin où le robot tient entièrement, le constructeur lève une `ValueError` : sinon la stratégie serait coupée dès le départ, et le robot resterait immobile tout le match.

`run(strategy, match) -> NavResult` joue la stratégie, puis ramène le robot.

**1. Estimation.** À chaque `period`, depuis la pose du dernier `MOTION_STATUS`, le temps de retour vers la première pose candidate qui a un chemin est publié.

**2. Déclenchement.** Le retour part dans trois cas :

- le temps restant est au plus `return_time + reserve + period`. La période s'ajoute parce que l'estimation n'est regardée qu'à chaque période : le retour part ainsi avec au moins `return_time + reserve` devant lui, jamais moins ;
- aucune pose n'a de chemin : on ne peut pas donner plus de temps à la stratégie ;
- la stratégie se termine (fin, ou `abort`).

Une exception de la stratégie traverse `run`, sans retour, même levée pendant son annulation (une liaison morte à l'arrêt de son mouvement, par exemple) : le `SafetyMonitor` en fait un `FAULT` (8.2).

**3. Retour.**

- La stratégie est annulée, puis attendue jusqu'au bout. `returning` passe à vrai ; c'est le moment où 8.1 enverra `END_BUDGET` ([ADR 0007](0007-match-state-machine.md)).
- Le robot va vers les poses candidates dans l'ordre. Chaque `go_to` vise la pose sans orientation finale (l'empreinte est un disque), en marche avant (le lidar voit devant tout le trajet), à `speed`, avec `tolerance`, jusqu'à la fin du match.
- Une pose prise par un adversaire donne `NO_PATH` (le but est dans un obstacle) ou `BLOCKED_BY_OPPONENT` : on essaie la suivante, comme après un `MOTION_FAULT`. Après un tour complet sans succès, on attend une période avant de recommencer, pour ne jamais boucler sans que le temps avance.
- `run` rend `ARRIVED` dans une pose, ou `TIMEOUT` à la fin du match.

**4. Lâcher à l'arrivée.** Une fois arrivé, `release_all(final=False)`, puis chaque actionneur part vers sa position rentrée, tous en même temps, au plus tard à la fin du match. Un rangement qui ne finit pas `DONE` est journalisé.

**Annulation.** Annuler `run` annule la stratégie, ou le retour, et l'attend. Un `go_to` annulé arrête le robot (ADR 0010). Aucune commande ne part ensuite : c'est ce dont 8.1 et 8.2 ont besoin avant `stop(URGENT)` et `release_all(final=True)`.

**Ce que la fin de match ne touche pas.**

- Le monde : les actions ont déjà déclaré ce qu'elles portent ([ADR 0017](0017-actions-and-strategy-executor.md)).
- Le minuteur de fin à 100 s, qui reste dans 8.1 et ne dépend pas de la stratégie (RG H.3).

**Journal.** Logger `strategy.endgame`, en `événement clé=valeur` :

- `return_start` avec sa raison (`time`, `no_path` ou `strategy_end`) ;
- `end_pose_missed` ;
- `stow_failed` ;
- `endgame_end`.

### Écart : lâcher à l'arrivée, et non avant de partir

La section 9.2 et la TODO 7.4 lâchent tout avant le retour. Cela pose deux problèmes :

- les pierres tombent là où le robot tourne puis repart, et la carte ne les connaît pas ([ADR 0013](0013-navmap-planner.md)) ;
- le Graal lâché ne serait plus « porté » : la zone interdite qui garde le robot dans le château tomberait ([ADR 0018](0018-rules-2027.md)), alors qu'il ne doit jamais en sortir (RJ E.2.b).

À l'arrivée, au contraire :

- les éléments portés restent dans le rayon du robot, qui compte déjà ce qu'il porte ;
- le Graal porté garde le robot dans le château, et il est lâché dans la salle du trône, donc dans le château ;
- plus rien n'est tenu à la fin, ce que demandent RJ E.1.b et E.2.b.

Si le retour n'aboutit pas, le minuteur de 8.1 relâche tout à 100 s (`release_all(final=True)`).

## Alternatives écartées

- **Lâcher avant de partir** (section 9.2) : voir l'écart ci-dessus.
- **Estimer avec les adversaires** : l'estimation suivrait leurs mouvements, et un adversaire garé sur le chemin couperait la stratégie trop tôt.
- **Une durée de retour fixe** : trop longue près de la salle du trône, trop courte à l'autre bout de la table.
- **Tester l'occupation d'une pose à part** : `go_to` le dit déjà, en planifiant avec les adversaires, et le dit encore si un adversaire arrive pendant le trajet.
- **Viser une pose où le robot ne tient qu'en partie** quand aucune ne le loge entièrement : cela cache une erreur de configuration qu'on peut voir au démarrage. Le test de l'édition vérifie que chaque pose candidate tient avec `config/robot.json`.

## Conséquences

- 8.1 lance `Endgame.run(executor.run(match), match)`, envoie `END_BUDGET` quand `returning` passe à vrai, et garde son propre minuteur de fin. Ce minuteur coupe tout à 100 s moins `hard_stop_margin_s`, alors que la fin de match vise la fin du match : `end_reserve_s` doit couvrir cette marge : 9.2 refuse au lancement une stratégie dont la réserve est plus courte.
- 9.1 ajoute les positions rentrées des actionneurs à la config. 9.2 compose `Endgame` avec elles, la section `endgame` et `end_reserve_s` de la stratégie.
- La section 9.2 de l'architecture et la ligne de la TODO 7.4 sont réécrites pour le lâcher à l'arrivée.
- À valider sur le matériel :
  - vitesses du retour ;
  - tolérance de la pose de fin ;
  - pose de fin avec l'empreinte réelle du robot, qui n'est pas un disque ;
  - positions rentrées des actionneurs, qui ne reprennent rien de ce qui vient d'être lâché : une pince qui se referme dessus le tiendrait encore à la fin (RJ E.1.b, E.2.b).
- À faire confirmer (FAQ) : les pierres portées, lâchées à l'arrivée dans la salle du trône, sont dans la cour. Comptent-elles parmi les 3 pierres stockées (RJ E.1.b) ?
