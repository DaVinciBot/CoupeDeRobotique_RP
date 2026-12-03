# ADR 0015 — Évitement

- **Statut** : proposé ; amende l'[ADR 0010](0010-clock-watch-motion-port.md) (`set_max_speed` borné à la vitesse du `GOTO` en cours, `None` lui rend sa vitesse, rien n'est envoyé sans changement) et précise l'[architecture, sections 8.4 et 8.5](../ARCHITECTURE%20RP%202027.md#84-évitement)
- **Date** : 2026-12-02
- **Cases** : [TODO 6.1](../TODO.md#61-zone-de-sécurité--domainsafety_zonepy), [TODO 6.2](../TODO.md#62-service-avoidance--servicesavoidancepy), [TODO 6.3](../TODO.md#63-réaction-du-navigator)

## Contexte

La navigation (5.1 à 5.4, [ADR 0013](0013-navmap-planner.md), [ADR 0014](0014-motion-plan-navigator.md)) mène le robot à une cible. Jusqu'ici, le `Navigator` rend `MOTION_FAULT` sur tout `STOPPED`. L'[architecture, section 8.4](../ARCHITECTURE%20RP%202027.md#84-évitement) décrit trois niveaux : la zone de sécurité, le ralentissement, puis l'attente et un nouveau chemin. La section 8.5 traite le lidar muet. Plusieurs points restaient ouverts :

- la taille de la zone quand le robot accélère encore et que le statut moteur date déjà un peu ;
- la zone sur laquelle décider les paliers de vitesse sans qu'ils oscillent : ralentir raccourcit une zone proportionnelle à la vitesse, ce qui lève le palier, puis le robot réaccélère ;
- le moment de passer en mode réduit près d'un élément ou d'une de nos constructions ;
- comment garder le renvoi de vitesse sous la `max_speed` du `GOTO`, qui est le contrat de l'ADR 0014 (un recul ne repart jamais plus vite que `reverse_max_speed`) ;
- comment le `Navigator` distingue un arrêt d'évitement d'une panne, et quand il abandonne ;
- comment interdire la désactivation de l'évitement en match (RG H.4).

## Décision

### Zone de sécurité (`domain/safety_zone.py`)

- Le robot est en **translation** si |v| > |ω|·r, avec r le rayon circonscrit (`geometry.radius_mm`). Sinon, il **tourne sur place**.
- **En translation**, la zone est un rectangle qui part de l'axe du robot dans le sens de `v` : le cap en marche avant, le cap + π en recul, avec `MotionStatus.v` négatif (point à valider). Sa longueur vaut r + distance d'arrêt + `margin`, et sa demi-largeur r + `margin`.
- **La distance d'arrêt est prise au pire cas** : `stopping_distance(|v| + décel·t)`. Le temps de réaction t vaut 0,18 s : 0,13 s pour le lidar (balayage et retard, 8.4), plus 0,05 s pour l'âge du statut moteur, publié à 20 Hz. Pendant t, le robot peut encore accélérer, et la zone couvre la vitesse qu'il peut avoir atteinte.
- **La décélération** est `control.max_accel_mps2`, la valeur `MAX_ACCEL` que 8.1 enverra à la Teensy (ADR 0010) : `stop(SMOOTH)` freine à cette valeur. Le firmware actuel freine plutôt à l'accélération du `MOVE` en cours (écart 1 de l'ADR 0010). Cela reste juste tant que le `Navigator` envoie `max_accel` = 0, qui vaut la limite de la carte.
- **À l'arrêt ou pendant une rotation sur place**, la zone est le disque de rayon r + `margin` centré sur le robot, comme dans l'architecture 8.4.
- **Limite connue, au départ d'une ligne droite.** Au premier balayage, le statut montre encore v = 0 : la zone n'est que le disque, et devant le robot elle ne dépasse son contour que de la marge. Or le robot peut accélérer avant le balayage suivant, et le pire cas demanderait `stopping_distance(décel·t)` de plus, environ 49 mm avec les valeurs provisoires. Un adversaire immobile entre la marge et cette distance n'est vu qu'au balayage suivant.
  - Avec la marge de 30 mm, la relecture n'estime aucun contact ; en mode réduit (10 mm), un contact d'environ 7 mm à environ 0,15 m/s.
  - Le cas est rare : le planificateur garde chaque chemin à distance des adversaires connus. Il faut qu'un adversaire arrive tout près du robot entre la planification et le départ de la ligne.
  - Une bande le long du cap, dans les deux sens, fermerait ce trou mais tourne avec le robot : avec r = 212 mm, ses coins balaient environ 0,38 m pendant une rotation, et un adversaire garé à 6 cm devant bloque toute sortie (`BLOCKED_BY_OPPONENT`). Elle a été écartée (voir plus bas).
  - La correction juste dirige la bande dans le sens de la ligne à venir, et rien pendant une rotation. Il faut pour cela que le port moteur expose la commande en cours : c'est une case de la TODO 6.1, à faire avec 15.1.
- Une piste arrête le robot dès que son disque touche la zone.

### Ralentissement par paliers

- **La zone d'anticipation** est un rectangle de longueur fixe `lookahead` (500 mm) devant l'avant du robot, de demi-largeur r : la bande qu'il va balayer. Sa longueur ne dépend pas de la vitesse. Ralentir ne fait donc pas sortir l'obstacle, et le palier ne se lève pas tout seul.
- **Les paliers** :
  - `slowdown_speed` (0,3 m/s) si une piste touche la zone d'anticipation ;
  - `reduced_speed` (0,2 m/s) en mode réduit ;
  - le plus petit des deux s'ils s'appliquent ensemble ;
  - `None` sinon : le `GOTO` reprend sa vitesse.
- **Aucun palier pendant une rotation.** Renvoyer un `GOTO` pendant sa rotation le fait freiner jusqu'à l'arrêt, puis repartir (ADR 0003).
- Le service n'appelle `set_max_speed` que quand le palier change pour le `move_id` en cours. Un nouveau `GOTO` repart à sa propre vitesse.

### Mode réduit et masquage

- **Mode réduit automatique.** Il s'enclenche dès qu'une empreinte connue touche la zone d'anticipation, ou le disque pendant une rotation. Une empreinte connue est un élément encore en place (`navmap.elements_in_place`) ou une de nos constructions. La marge passe alors de `margin` (30 mm) à `reduced_margin` (10 mm), et le palier `reduced_speed` s'applique. La distance d'arrêt reste : la zone est raccourcie, jamais supprimée (8.4).
- **Masquage.** Une piste dont le centre est à `mask_margin` (30 mm) ou moins d'une de nos constructions est ignorée. Un robot adverse est bien plus gros, et son centre reste plus loin (8.4).

### Port moteur : un renvoi borné (amende l'ADR 0010)

- `set_max_speed(max_speed: float | None)` envoie le minimum entre `max_speed` et la `max_speed` du `GOTO` tel que `move()` l'a reçu. Une `max_speed` de 0, la limite de la carte, ne borne rien. `None` rend au `GOTO` sa vitesse.
- Rien n'est envoyé si la vitesse bornée est déjà celle du `GOTO`, ce qui évite de remettre à zéro la détection de blocage pour rien. C'est le cas d'un recul à 0,2 m/s avec un palier à 0,3 m/s. La méthode rend `True` tant que le `GOTO` tourne.
- Le reste du contrat de l'ADR 0010 ne change pas : `False` sans `GOTO`, après `stop()` ou après `stop(URGENT)` ; `ValueError` si la vitesse n'est pas finie ou si elle est ≤ 0.
- La borne vit dans le port parce qu'il est le seul à connaître le `GOTO` reçu. L'évitement n'a pas à connaître `reverse_max_speed`.

### Service `Avoidance` (`services/avoidance.py`)

- **Un tour par balayage**, par `lidar.tracks().wait_next(lidar_timeout)` ([ADR 0012](0012-world-model.md)). `lidar_timeout` vaut `world.lidar_tracks_ttl_s` (300 ms, 8.5) : au-delà, les pistes ne servent plus à décider. Tant que le lidar est muet, un tour par statut de la carte moteur (20 Hz).
- **Les données** :
  - les pistes du balayage reçu, car le lidar fait foi, sans attendre la tâche qui remplit le monde ;
  - la pose, `v` et `ω` du dernier statut moteur, comme pour le `Navigator` (ADR 0014) ;
  - nos constructions et les éléments en place, tirés du snapshot du `WorldModel`.
- Le service n'agit que si le statut moteur est `MOVING`.
- **L'arrêt.** Le service publie `ObstacleStop(move_id, stamp, cause, tracks)` une seule fois, avant d'envoyer `stop(SMOOTH)`. La cause vaut `OBSTACLE` ou `LIDAR_MUTE`. Tant que le statut montre ce `move_id` en `MOVING`, `stop(SMOOTH)` est renvoyé à chaque tour, car la trame n'est pas acquittée (ADR 0010).
- **Le statut** `AvoidanceStatus(stamp, lidar_alive, last_stop)` est publié dans un `Watch` à chaque tour.
- **Lidar muet** : le mouvement en cours est arrêté. Ensuite, chaque statut de la carte est regardé : un mouvement qui apparaît `MOVING` est arrêté aussitôt, même s'il a été lancé juste avant que le lidar soit déclaré muet. Attendre un nouveau délai de 300 ms le laisserait rouler à l'aveugle jusqu'à 600 ms après le dernier balayage.
- **Aucun interrupteur.** La section `navigation.avoidance` n'a pas de champ `enabled`, et le décodage refuse tout champ inconnu (`forbid_unknown_fields`). Éteindre l'évitement demanderait donc de changer le code, pas la config (RG H.4).

### Réaction du `Navigator` (6.3)

- Le constructeur prend `Watch[AvoidanceStatus]` et les `AvoidanceSettings`, pas le service : le `Watch` se remplace facilement dans les tests.
- **Aucun départ tant que le lidar est muet** (8.5). Chaque plan et chaque mouvement attendent `lidar_alive`, avec l'échéance pour borne. Cela vaut pour `go_to`, `push_until_blocked` et `recalibrate`.
- **Un `STOPPED` dont le `move_id` est celui du dernier `ObstacleStop`** n'est plus un `MOTION_FAULT` :
  - **cause `LIDAR_MUTE`** : le `Navigator` attend que le robot soit immobile, puis replanifie depuis la pose mesurée dès le retour du lidar. Cet arrêt ne compte pas ;
  - **cause `OBSTACLE`** : l'arrêt compte. Au `max_stops`-ième arrêt (3), le `Navigator` rend `BLOCKED_BY_OPPONENT`. Sinon, il attend au plus `wait_s` (1,5 s, borné par l'échéance) que la ligne droite vers la cible du `GOTO` interrompu soit libre. Pour ce test (`way_blocked`), les adversaires sont gonflés de `margin` puis de la distance de planification, et il est refait à chaque statut de l'évitement. Ensuite, le `Navigator` replanifie depuis la pose mesurée, avec les adversaires comme obstacles ;
  - s'il n'y a pas de chemin après au moins un arrêt, il rend `BLOCKED_BY_OPPONENT`. Avant tout arrêt, un chemin introuvable reste `NO_PATH` ;
  - ces replanifications ne consomment pas la correction unique de l'ADR 0014.
- **Les pistes sur nos constructions sont masquées** pour la planification et pour `way_blocked`, comme dans l'évitement : la construction est déjà un obstacle de la carte, et la même piste ne doit pas être ignorée par l'un et contournée par l'autre.
- **Les adversaires sont gonflés de `avoidance.margin`** dans la planification et dans `way_blocked`. Ainsi, le chemin qui contourne un adversaire reste hors de la zone de sécurité le long de chaque segment, et le robot ne s'arrête pas en le dépassant.
- **Jamais de passage en force.** La zone surveille chaque mouvement sans exception, et le `Navigator` abandonne au 3e arrêt.

### Configuration

| Clé de `config/robot.json` | Valeur | Origine |
| --- | --- | --- |
| `control.max_accel_mps2` | 1,0 | provisoire, à mesurer ; c'est le `MAX_ACCEL` de 8.1 |
| `navigation.avoidance.reaction_time_s` | 0,18 | provisoire : 0,13 s de lidar + 0,05 s d'âge du statut |
| `navigation.avoidance.margin_mm` | 30 | provisoire |
| `navigation.avoidance.reduced_margin_mm` | 10 | provisoire |
| `navigation.avoidance.reduced_speed_mps` | 0,2 | provisoire |
| `navigation.avoidance.lookahead_mm` | 500 | provisoire |
| `navigation.avoidance.slowdown_speed_mps` | 0,3 | provisoire |
| `navigation.avoidance.mask_margin_mm` | 30 | provisoire |
| `navigation.avoidance.wait_s` | 1,5 | architecture 8.4 |
| `navigation.avoidance.max_stops` | 3 | architecture 8.4 |

Les valeurs provisoires sont listées dans `provisional`, que le profil `match` refusera (9.1). Le délai du lidar muet est `world.lidar_tracks_ttl_s`.

## Alternatives écartées

- **Une zone à la vitesse mesurée seulement** : elle est trop courte si le robot accélère encore, d'autant que le statut a jusqu'à 50 ms d'âge.
- **Une bande le long du cap, dans les deux sens, à l'arrêt et pendant une rotation** : elle ferme la limite du départ d'une ligne droite, mais elle tourne avec le robot et l'empêche de quitter un adversaire garé près de lui. Écartée après la relecture.
- **La bande vers l'avant seulement, quand ω est presque nul** : moins de blocages, mais un seuil heuristique, et un adversaire à moins de 8 cm devant bloquerait encore les départs.
- **Des paliers décidés sur une zone proportionnelle à la vitesse** : ralentir raccourcit la zone, l'obstacle en sort, le palier se lève et le robot réaccélère. Les paliers oscillent, et chaque renvoi remet à zéro la détection de blocage (écart 5 de l'ADR 0010).
- **Une borne calculée par l'évitement** : il lui faudrait connaître la `max_speed` de chaque `GOTO`, `reverse_max_speed` compris, alors que seul le port l'a reçue.
- **Un mode réduit demandé par la stratégie, étape par étape** : une étape oubliée laisserait la zone pleine près d'un élément, d'où des arrêts inutiles, ou la laisserait réduite loin de tout.
- **Un interrupteur `enabled` refusé seulement en profil `match`** : il resterait un moyen d'éteindre l'évitement par erreur, et le profil `test` n'en a pas besoin, puisque le faux lidar suffit.
- **`BLOCKED_BY_OPPONENT` dès le premier chemin introuvable** : la TODO 6.3 le réserve au robot arrêté par l'évitement. Avant tout arrêt, `NO_PATH` dit seulement que la carte n'a pas de chemin.
- **Attendre toujours `wait_s` en entier** : on perd du temps quand l'adversaire s'en va vite.
- **Planifier avec les adversaires à leur seul rayon** : le chemin longerait alors l'adversaire dans la zone de sécurité, et chaque contournement finirait par un arrêt.
- **Un `Navigator` qui lit directement le service `Avoidance`** : il dépendrait d'une tâche en cours d'exécution, alors qu'un `Watch` se remplace dans les tests.

## Conséquences

- **8.1** envoie `control.max_accel_mps2` comme `MAX_ACCEL`. Les mouvements gardent `max_accel` = 0 tant que l'écart 1 de l'ADR 0010 n'est pas corrigé dans le firmware.
- **9.1** : la section `control` accueillera les autres réglages de l'asservissement (5.6).
- **9.2** lance `Avoidance.run()` dans le `TaskGroup`, avec la tâche qui copie les pistes dans le `WorldModel`, et passe `avoidance.status()` au `Navigator`.
- **9.1**, quand la vitesse max entrera dans la config : vérifier que la zone d'anticipation dépasse la zone d'arrêt à cette vitesse. Sinon, le robot s'arrête sans avoir ralenti. Avec les valeurs provisoires et r = 212 mm, l'écart n'est plus que de 116 mm à 0,5 m/s, et il s'annule vers 0,63 m/s.
- **11.2 et 15.1** : `SimMotion` et l'adaptateur de la Teensy implémentent le `set_max_speed` borné, et les tests de contrat du `MotionPort` le vérifient, `GOTO` à la limite de la carte compris.
- **6.1, avec 15.1** : la bande de départ orientée dans le sens de la ligne à venir, qui demande au `MotionPort` d'exposer la commande en cours (amendement de l'ADR 0010).
- **7.x et 14** : une action qui commande le `MotionPort` sans passer par le `Navigator` doit, comme lui, attendre `lidar_alive` avant chaque mouvement. Elle doit aussi choisir elle-même une vitesse basse, car les paliers ne valent que pour un `GOTO`.
- **Propositions 4 et 5 de l'ADR 0010** : elles devaient être tranchées avant 6.2, qui est codée avant elles. Tant que la proposition 4 reste ouverte, un renvoi qui croise un `BLOCKED` relance le robot vers son point. Le service limite ce risque en ne renvoyant le `GOTO` qu'à un changement de palier.
- **Points à valider** :
  - les valeurs provisoires ci-dessus, à régler sur table (21.1) ;
  - la limite au départ d'une ligne droite, à mesurer sur table avec la décélération et le temps de réaction réels ;
  - le signe de `MotionStatus.v` en recul ;
  - ce que le lidar voit des éléments en place et de nos constructions, dont dépendent le masquage et le mode réduit.
- **Non pris en compte** : la vitesse de l'adversaire. Un adversaire rapide qui fonce sur le robot réduit la marge réelle. La marge se règle sur table, et l'architecture ne demande pas de prédiction.
