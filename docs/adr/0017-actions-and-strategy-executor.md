# ADR 0017 — Actions et exécuteur de stratégie

- **Statut** : proposé ; complète l'[ADR 0006](0006-edition-interface.md) (`Edition.register_actions`)
- **Date** : 2026-12-05
- **Cases** : [TODO 7.1](../TODO.md#71-registre-dactions), [TODO 7.3](../TODO.md#73-strategyexecutor--servicesstrategy_executorpy)

## Contexte

Une stratégie nomme ses actions par type (`pick_stones`, `wait`…, [architecture, section 9.1](../ARCHITECTURE%20RP%202027.md#91-format)). Le socle doit les exécuter sans connaître le thème. La TODO 7.1 fixe la forme d'un handler, `async (ctx, action) -> ActionResult`, et le contenu du contexte : actionneurs, monde, navigator, horloge. Trois points restaient ouverts :

- comment une action rend ses mises à jour du monde, alors que le `WorldModel` est le seul à écrire ([ADR 0012](0012-world-model.md)) et qu'une action peut être annulée à l'échéance de son étape ;
- comment une action fait ses mouvements courts (approche finale, recul) sans rouler à l'aveugle ([ADR 0015](0015-avoidance.md)) ;
- où vivent les types, sachant que `domain` n'importe pas `services` ([ADR 0008](0008-brain-layers.md)).

## Décision

### Types

- **`domain/actions.py`** est pur. Il contient :
  - `ActionOutcome` : `DONE`, `FAILED`, `SKIPPED` ;
  - `ActionResult(outcome, reason)`, avec les constructeurs `done()`, `failed(reason)` et `skipped(reason)` ;
  - `ElementChange(element_id, state)`.

  `FAILED` veut dire « essayé, raté » ; `SKIPPED` veut dire « pas essayé » (refus du règlement, plus rien à faire).
- **`services/actions.py`** contient :
  - `ActionContext` ;
  - `Handler = Callable[[ActionContext, Action], Awaitable[ActionResult]]` ;
  - `ActionRegistry` : `register(type_name, handler)` (`ValueError` sur un doublon), `get(type_name)` (`KeyError`), `types()` ;
  - les actions génériques `wait` (attend `action.duration` sur la `Clock`) et `noop`, enregistrées par le constructeur du registre.

  Ce module est dans `services`, parce qu'il porte le `Navigator` dans le contexte. Les éditions l'importent, ce que l'ADR 0006 prévoyait.
- `check_strategy` reçoit `registry.types()` : le test des stratégies d'une édition lit les types dans le registre.

### Le monde : des changements déclarés aussitôt

Le contexte ne donne pas le `WorldModel`, mais deux fonctions fournies par l'exécuteur :

- `snapshot()` lit le monde ;
- `report(change)` déclare un `ElementChange` ou une `Construction`. L'exécuteur l'écrit aussitôt (`mark_element` avec `Source.STRATEGY`, ou `add_construction`).

L'`ActionResult` ne porte donc que l'issue et sa raison. Une action annulée à l'échéance de son étape, ou par la fin de match, a déjà déclaré ce qu'elle a fait. Par exemple, une pince fermée sur un élément le rend « porté » tout de suite, et les zones interdites qui en dépendent s'appliquent au trajet suivant.

### Mouvements d'une action : seulement par le `Navigator`

Le contexte ne donne pas le `MotionPort`. Pour une approche ou un recul, l'action appelle `Navigator.straight(distance, max_speed, deadline)` : une ligne droite (`STRAIGHT`) qui passe par le même chemin que les autres mouvements du `Navigator`.

- Elle ne démarre que si le lidar est vivant (section 8.5).
- `max_speed` doit être strictement positive. L'évitement ne ralentit qu'un `GOTO`, donc l'action choisit elle-même une vitesse basse (ADR 0015).
- En recul, la distance et la vitesse restent sous `reverse_max_distance` et `reverse_max_speed` ([ADR 0014](0014-motion-plan-navigator.md)).
- Une valeur hors bornes lève une `ValueError` au lieu d'être rabotée, comme pour `push_until_blocked`.

La case « une action qui commande le `MotionPort` attend `lidar_alive` » est ainsi tenue par construction : aucune action ne le commande.

### Contexte

`ActionContext` contient :

- `actuators`, `navigator`, `clock` ;
- `side`, le côté de la stratégie ;
- `deadline`, la fin de l'étape, finie, sur la `Clock` ;
- `snapshot` et `report`.

L'exécuteur crée un contexte par action.

### Actions 2027 (`editions/cdr_2027/actions.py`)

Les séquences sont plausibles, en attendant la méca (TODO 14) : elles servent à jouer une stratégie en simulation, pas à décrire le robot.

- **Noms et valeurs.**
  - Les noms d'actionneurs et de positions sont dans le code ([architecture, section 10](../ARCHITECTURE%20RP%202027.md#10-actionneurs)) : `gripper` `open` / `closed`, `lift` `low` / `carry` / `high`, `launcher` `armed` / `fire`. La case 9.2 vérifiera qu'ils existent dans `robot.json`.
  - Les valeurs sont dans `editions/cdr_2027/actions.json`, toutes dans sa liste `provisional` : approche et sa vitesse, distance entre le centre du robot et l'élément tenu, délai des actionneurs, hauteur de transport, nombre de tirs.
- **Séquences.**
  - Une action part de la pose de son étape. Elle s'approche en ligne droite, commande les actionneurs, puis recule de la même distance.
  - Un élément posé l'est devant le robot, en travers. Une construction posée est déclarée comme obstacle ([ADR 0013](0013-navmap-planner.md)) ; pour une porte, seulement ses deux piliers.
- **Ce que fait chaque action.**
  - `pick_stones` prend toute la pile de la carrière de la pierre `element_id`.
  - `build_wall`, `build_tower` et `build_gate` posent 3, 1 et 3 pierres (RJ E.1.b).
  - `store_stones` pose toutes les pierres portées.
  - `raise_grail` prend notre Graal là où il est. Une fois porté, la même action le pose, levé, sur ce qui est devant le robot. Une stratégie la donne donc deux fois : dans la salle du trône, puis devant le support.
  - `shoot_balls` arme puis tire chaque boulet.
- **Ordre des déclarations.**
  - Une pierre est déclarée portée une fois la pince fermée.
  - Le Graal est déclaré porté dès que la pince commence à se fermer : tenu ou non, le robot doit le garder dans le château (RJ E.2.b, [ADR 0018](0018-rules-2027.md)).
- **Issues.**
  - Un actionneur `BLOCKED` ou `TIMEOUT`, une ligne droite qui n'arrive pas, ou des pierres qui manquent pour construire donnent `FAILED`.
  - Une carrière vide, un Graal qui n'est plus à sa place, ou une pince déjà pleine donnent `SKIPPED`.
- **Tests.** Les tests de l'édition lisent les bornes de recul dans `config/robot.json`, et `max_height` dans `config/match.json` pour la hauteur de transport. `FakeActuators` garde la liste de ses commandes (`commands`), comme `FakeMotion.moves`.

## Alternatives écartées

- **Changements dans l'`ActionResult`**, appliqués à la fin de l'action : une action annulée ne rend rien, et ses changements seraient perdus. Par exemple, un Graal pris mais inconnu du monde serait emmené hors du château (RJ E.2.b).
- **Le `WorldModel` dans le contexte** : chaque action deviendrait un écrivain du monde, et rien n'empêcherait d'écrire hors de `Source.STRATEGY`.
- **Le `MotionPort` dans le contexte**, chaque action attendant elle-même `lidar_alive` : la règle de l'ADR 0015 dépendrait de la discipline de chaque action d'édition.

## Conséquences

- `Edition.register_actions(registry)` entre dans le `Protocol` (ADR 0006). `_template` n'enregistre rien.
- `Navigator.straight` s'ajoute à `go_to`, `push_until_blocked` et `recalibrate`.
- Le registre est créé par la composition (9.2) : `ActionRegistry()`, puis `edition.register_actions(registry)`, puis `check_strategy(..., action_types=registry.types())`.
