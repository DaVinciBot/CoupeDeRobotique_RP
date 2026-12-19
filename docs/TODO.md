# TODO — Robot principal CDR 2027

Checklist de tout ce qu'il faut faire pour le robot principal, dans l'ordre où le faire. Elle suit le document d'architecture (`docs/ARCHITECTURE RP 2027.md`) ; les numéros entre parenthèses renvoient à ses sections.

**Ordre de travail.** Le socle du dépôt d'abord (section 1). Ensuite, deux parties avancent en même temps, chacune dans son ordre, sans attendre l'autre :

- le brain et la Pi : sections 2 à 11, 15.3, 15.4, puis 16 à 20, testées sur le faux matériel et le simulateur, sans carte Teensy ;
- les cartes Teensy : sections 12 à 14, contrats d'abord, testées en `native` et sur la Teensy virtuelle, sans le brain.

Elles se rejoignent dans les adaptateurs des cartes Teensy (15.1, 15.2), puis sur la table (section 21). Les points de rencontre sont dans le tableau ci-dessous. Une case qui attend une case de l'autre partie, ou placée plus loin dans la sienne, le dit : « (attend 12.1) ». Sans cette mention, une case ne dépend que des cases au-dessus d'elle dans sa partie.

**Une Teensy, puis deux (ADR 0022).** La carte logique V3 n'a qu'un emplacement Teensy. En attendant les shields de l'élec, les firmwares moteur et actionneurs tournent ensemble sur cette carte (`firmware/teensy_combined/`), mais ils sont écrits comme si chacun avait la sienne. Le passage à deux cartes est la case 15.5.

**Règles pour cocher une case.**

- Une PR par case, ou par petit groupe de cases d'une même sous-section. Jamais une PR « brain v1 ».
- Une case n'est cochée qu'une fois la PR mergée dans `dev`, tests compris.
- Une décision qui n'est pas dans le document d'architecture → un ADR court dans `docs/adr/`, référencé dans la PR.
- Un point qui bloque une case et dépend d'une autre équipe → l'ajouter à la section « Points à valider » en fin de fichier.

**Jalons.** Ils servent à savoir où on en est, pas à cocher.

| Jalon | Critère |
| --- | --- |
| A — Brain testable | Sections 1 (hors firmware) à 4 faites : `uv run pytest` couvre domain, ports et modèle du monde |
| B — Match sur faux matériel | Sections 5 à 10 faites : la stratégie `homologation` se joue de bout en bout sur le faux matériel |
| C — Match simulé en CI | Section 11 faite : la matrice de scénarios passe en CI |
| D — Brain sur la vraie base | Sections 12.1, 12.3 (hors messages actionneurs), 13 et 15.1 faites : la stratégie `homologation` roule sur la table |
| E — Homologable | Section 21.2 faite, à la pré-coupe au plus tard |

Les jalons A à C ne demandent aucune carte Teensy, et les sections 12 à 14 ne demandent pas le brain : D les réunit.

**Points de rencontre.** Les cases dont dépendent des cases d'une autre partie, ou placées avant elles, et ce qui permet d'avancer sans les attendre.

| Point de rencontre | Case | Nécessaire à | En attendant |
| --- | --- | --- | --- |
| Contrat brain ↔ Teensy moteur | 12.1 | 12.3 (messages moteur), 13.4, 15.1 ; détails de 6.2, 8.1, 8.3 et 19.2 | Le brain code contre `MotionPort` (case 3.3, ADR 0010) avec `FakeMotion` (case 3.5) et `SimMotion` (case 11.2) |
| Contrat brain ↔ Teensy actionneurs | 12.2 | 12.3 (messages actionneurs), 14, 15.2 | Le brain code contre `ActuatorPort` (case 3.4) avec `FakeActuators` (case 3.5) |
| usb_com v2 | 12.3 | 13.4, 13.5, 15.1, 15.2 | Le brain n'utilise pas usb_com avant la section 15 |
| Teensy virtuelle | 13.5 | 15.1 | `SimMotion` (case 11.2) pour les scénarios de match |
| Shields moteur et actionneurs (élec, ADR 0022) | — | 15.5 | Firmware combiné sur la carte logique V3 (case 1.1) |
| Format UDP du lidar | 16.1 | 11.3 (sortie UDP du lidar simulé), 16.2 | `SimLidarTracks` (case 11.3) |

---

## 1. Socle du dépôt

### 1.1 Arborescence

- [x] Créer l'arborescence de la section 14.1 : `packages/`, `dashboard/`, `firmware/`, `lidar_driver/`, `editions/`, `config/`, `deploy/`, `tools/`, `docs/adr/`.
- [x] Ranger le firmware moteur dans `firmware/teensy_motor/`.
- [ ] Ranger le firmware actionneurs dans `firmware/teensy_actuators/`.
- [ ] Firmware combiné de la carte logique V3 dans `firmware/teensy_combined/` : un `main` qui assemble `motion_control` et `actuators` et leur distribue les messages, environnements `teensy41` et `native` comme les deux autres ; son test `native` vérifie qu'aucune broche ni aucun timer n'est déclaré par les deux modules (ADR 0022, attend 13.1 et 14).
- [x] Ranger le container lidar dans `lidar_driver/`.
- [x] Ne pas reprendre le code Python de 2026 (config exécutée à l'import, `sys.path.append`, `loggerplusplus`, taskbrain) : s'en servir comme référence seulement.
- [x] ADR 0001 « Organisation du dépôt 2027 ».

### 1.2 Workspace uv

- [x] `pyproject.toml` racine : `[tool.uv.workspace] members = ["packages/*"]`, `requires-python = ">=3.14,<3.15"`.
- [x] `.python-version` = `3.14`.
- [x] `packages/brain/` : `pyproject.toml` (paquet `dvb-brain`, module `dvb_brain`), `src/dvb_brain/{domain,services,ports,adapters,app}/__init__.py`, `tests/`.
- [x] Squelettes vides avec la même structure : `packages/usb_com`, `packages/lidar`, `packages/net`, `packages/supervisor`, `packages/sim`, `packages/common_msgs` (messages entre processus, 5.2).
- [x] Dépendances runtime du brain limitées à `msgspec`, `numpy`, `shapely>=2`. Les autres (`pyzmq`, `pyserial-asyncio-fast`, `gpiozero`, `lgpio`) arrivent avec l'adaptateur qui en a besoin.
- [x] Groupe dev : `pytest`, `pytest-asyncio`, `pytest-benchmark`, `hypothesis`, `ruff`, `pyright`, `pre-commit`, `import-linter`.
- [x] Vérifier qu'il existe une roue aarch64 pour Python 3.14 de chaque dépendance : `uv pip compile --python-version 3.14 --python-platform aarch64-unknown-linux-gnu --only-binary :all:`. Noter les exceptions dans un ADR.
- [x] `uv.lock` commité ; `uv sync --frozen` partout.

### 1.3 Qualité

- [x] `ruff` : `line-length = 100`, règles `E,F,I,UP,B,SIM,RUF,ASYNC,PTH,N`, formatage activé.
- [x] `pyright` en mode `strict` sur `packages/*/src`, `basic` sur les tests.
- [x] `.pre-commit-config.yaml` : ruff format, ruff check, pyright (hook local).
- [ ] `clang-format` pour le firmware, vérifié en CI.
- [x] Contrôles du socle :
  - [x] règles import-linter (`[tool.importlinter]` du `pyproject.toml` racine) : le socle n'importe jamais `editions.*` ; `domain` n'importe ni `services`, ni `adapters`, ni `app`, ni asyncio, ni les modules d'entrée-sortie et d'horloge (`pathlib`, `os`, `io`, `time`, `datetime`, `socket`, `subprocess`, `threading`) ; couches du brain dans l'ordre de la section 5.3, `services` et `adapters` indépendants (ADR 0008) ;
  - [x] `tools/core_check/theme_words.py` : cherche les mots du thème dans le socle et dans `config/match.json` (`pierre`, `stone`, `graal`, `grail`, `catapulte`, `château`, `castle`, `écurie`, `chevalier`…) et échoue s'il en trouve (0) ;
  - [x] `tools/core_check/theme_coordinates.py` : recherche des coordonnées du thème dans le socle, d'après les `arena.json` des éditions.
- [x] Revue avant push des changements faits avec Claude Code (ADR 0009) : skill `review-branch`, agents `dvb-*`, hook git `pre-push` réservé à Claude (`tools/review_gate/`) qui refuse un push sans tampon de revue et toute signature de Claude.

### 1.4 CI — `.github/workflows/ci.yml`

- [x] Job `python` : `astral-sh/setup-uv`, `uv sync --frozen`, ruff, pyright, import-linter, core_check, pytest.
- [x] Job `firmware` : `pio run -e teensy41` et `pio test -e native` pour chaque firmware.
- [ ] Les trois firmwares compilés par ce job : combiné, moteur seul, actionneurs seuls. Une PR qui casse l'un des trois ne passe pas (ADR 0022). Le job prend déjà chaque `firmware/*/` : la case est faite quand les trois dossiers existent.
- [x] Job `dashboard` (quand il existe) : `pnpm install --frozen-lockfile`, lint, typecheck, Vitest, build.
- [x] Rendre les jobs obligatoires dans le ruleset de `dev`.

### 1.5 Documentation de base

- [x] README : prérequis (uv, PlatformIO, pnpm), installation, lancer les tests, structure du dépôt.
- [x] CONTRIBUTING : Conventional Commits, une relecture par PR, ADR pour les décisions.
- [x] `editions/_template/` vide mais complet (table, zones, éléments, actions, règles, simulation, stratégie d'homologation), rempli au fil des sections 2 et 7.

---

## 2. Brain — couche `domain` (pure, sans temps ni matériel)

### 2.1 Géométrie — `domain/geometry.py`

- [x] `Vec2` (m) : `+`, `-`, `*`, norme, `dot`, `cross`, `rotate`, `angle`. `@dataclass(frozen=True, slots=True)`.
- [x] `Pose` (m, rad) : `position`, `heading_vector`, `compose`, `inverse`, `to_local(p)`, `to_world(p)`.
- [x] `normalize_angle(a)` dans (−π, π], `angle_diff(a, b)`, `shortest_rotation(a, b)`.
- [x] `domain/units.py` : `mm_to_m`, `deg_to_rad` et inverses, utilisés seulement aux bords (3.1).
- [x] Tests Hypothesis : `compose(p, inverse(p))` = identité, `normalize_angle` idempotent, `to_world(to_local(x)) == x`.

### 2.2 Modèle générique de la table — `domain/arena.py`

- [x] `Side(Enum)` : `BLUE`, `YELLOW`.
- [x] `ZoneKind(StrEnum)` générique : `START`, `END`, `FORBIDDEN`, `EXCLUSIVE_OPPONENT`, `CONSTRUCTION`, `STORAGE`, `OBSTACLE`, `OTHER`.
- [x] `Zone` : `id`, `kinds: frozenset[ZoneKind]` (ADR 0002), `owner: Side | None`, `polygon` (m), `height` (m), `tags: frozenset[str]`, `mirror_id`.
- [x] `ElementSpec` : `id`, `kind: str` (défini par l'édition), `pose`, `size`, `mirror_id`.
- [x] `Arena` : dimensions, épaisseur des bordures, zones, éléments, tags ArUco par côté ; `zones_of(kind, side)`, `zone(id)`, `contains(zone_id, point)`, `polygon_inside(zone_id, footprint)`.
- [x] Schéma msgspec de `arena.json` (mm et degrés, ADR 0002) et décodage `parse_arena(data)` ; une erreur nomme le champ et la valeur, et `app/files.py` y ajoute le fichier (ADR 0008).

### 2.3 Symétrie — `domain/symmetry.py`

- [x] `mirror_pose(pose, table_width)` : x → L − x, θ → π − θ, normalisé (9.5).
- [x] `mirror_zone_id`, `mirror_element_id` via `mirror_id`.
- [x] Tests : `mirror(mirror(p)) == p` (Hypothesis) ; chaque zone a un symétrique de même aire.

### 2.4 Table 2027 — `editions/cdr_2027/arena.json`

- [x] Plateau 3000 × 2000 mm, bordures 22 mm d'épaisseur et 70 mm de haut (RJ D.2).
- [x] Salles du trône 500 × 500 mm, aires de départ et d'arrivée (RJ D.3) : `START` + `END`.
- [x] Cours du château, remparts (murs 200 × 400 mm, tours Ø 200 mm), douves, écuries 200 × 300 mm, carrières (RJ D.4), relevés sur l'annexe du règlement (ADR 0004). La plateforme du calcul déporté (RG G) est hors de l'aire de jeu : non décrite (ADR 0002).
- [x] Remparts, cour et salle du trône adverses en `EXCLUSIVE_OPPONENT` : entrer dans une aire adverse à accès exclusif = forfait (RG H.4).
- [x] 30 pierres 320 × 110 × 110 mm, 3 par carrière (RJ D.4), avec leur `mirror_id`.
- [x] Tags ArUco : 1–5 bleu, 6–10 jaune (RG G.6), 13 sur les pierres (RJ D.4).
- [ ] Poses de fin candidates dans chaque salle du trône, robot entièrement dans la zone (RJ E.3). Une pose provisoire au centre de chaque salle ; reste à vérifier que l'empreinte réelle du robot y tient.
- [x] Test de chargement : symétrie de chaque zone, rien hors table, ids uniques.
- [ ] Relecture des coordonnées par une deuxième personne, plan de l'annexe à côté.

### 2.5 Barème et constantes de match

- [x] `editions/cdr_2027/scoring.json` : points de chaque action (RJ F, E.2.c, E.3.c). Aucun point dans le code.
- [x] Constantes génériques dans la config du socle (`config/match.json`) : durée 100 s (RG H.2), hauteur max 350 mm (RG F.3). La phase d'attaque à 85 s (RJ E.4) est une règle de l'année : dans `scoring.json` de l'édition (ADR 0005).

### 2.6 Format `cdr.strategy` — `domain/strategy_model.py`

- [x] Classes msgspec de la section 9.1 : `Strategy`, `Step`, `Move`, `Tolerance`, `Action`, `MoveMode(StrEnum)`, `OnTimeout` (`skip`, `abort`, `goto:<id>` parsé en type somme).
- [x] Conversion mm / deg → SI au chargement.
- [x] `mirror_strategy(strategy, arena)` : symétrie de chaque `move` et `element_id`, changement de `side`.
- [x] Validations statiques : `schema_version`, `kind`, ids d'étape uniques, cibles de `goto:` existantes, `element_id` connus, `actions[].type` enregistrés par l'édition, `not_before_s` ≤ 100. Les types d'action sont passés en paramètre jusqu'au registre (7.1) et à l'`Edition` (2.7) (ADR 0005).
- [x] `editions/cdr_2027/strategies/homologation.strategy.json` écrite à la main : sortir de la salle du trône, une action, revenir (RG I.3.b). Prise des pierres de `quarry_front_4` puis une tour ; poses d'approche provisoires.

### 2.7 Interface `Edition`

- [x] `Protocol` `Edition` (section 0) dans `app/edition.py` : `id`, `arena`, `scoring`, `rules` (ADR 0006). `register_actions` arrive avec le registre (7.1), `sim_elements` avec la simulation (11.1).
- [x] `MatchRules` générique dans `domain/match_rules.py` : `end_zones(side)` et `forbidden_zones(side, world)` (ADR 0014) ; `action_refusal` est arrivé avec la case 7.2 (ADR 0018).
- [x] Chargement par nom via `importlib` : `load_edition("cdr_2027")` appelle le `load()` du module et vérifie son `id`. `editions` est installé par le projet racine du workspace. Le nom sera lu dans la config en 9.1.

### 2.8 Machine à états du match — `domain/match_fsm.py`

- [x] `MatchState(Enum)` : `IDLE`, `INIT`, `READY`, `CALIBRATING`, `ARMED`, `RUNNING`, `ENDING`, `FINISHED`, `FAULT` (11.1).
- [x] `MatchEvent` : `LAUNCH`, `CHECKS_OK`, `CALIBRATE`, `ARM`, `DISARM`, `CORD_PULLED`, `END_BUDGET`, `T_END` ; `Fault(reason)` à part, avec sa raison (ADR 0007).
- [x] `transition(state, event) -> MatchState | Refused(reason)` avec une table explicite et `match` (ADR 0007). `T_END` termine aussi `RUNNING` (RG H.3) ; un nouveau `CALIBRATE` relance un recalage raté.
- [x] Depuis `ARMED`, seuls `DISARM` et `CORD_PULLED` ; `CORD_PULLED` ignoré dans tout autre état (RG F.6, faux départ RG H.4).
- [x] `FAULT` atteignable depuis tous les états non finaux, sortie seulement par relance manuelle : `FAULT` et `FINISHED` sont terminaux et refusent tout, une panne comprise, et la relance passe par une nouvelle exécution du brain (ADR 0007).
- [x] Test exhaustif : chaque paire (état, événement) a un résultat attendu.

---

## 3. Brain — ports et faux matériel

### 3.1 Horloge — `ports/clock.py`

- [x] `Clock` Protocol : `now()` (monotone, s), `async sleep(dt)`, `async sleep_until(t)`.
- [x] `SystemClock` dans `adapters/clock.py` (`time.monotonic`, `asyncio.sleep`) : `ports/` ne contient que les `Protocol` et `Watch` (ADR 0008, ADR 0010).
- [x] `FakeClock` dans `adapters/fake/clock.py` : `advance(dt)` réveille les `sleep` dans l'ordre et laisse les tâches réveillées tourner avant l'échéance suivante (ADR 0010).
- [x] `MatchClock` (domain, sans lecture d'horloge, ADR 0008) : créée à `t0`, `elapsed(now)`, `remaining(now)`, `in_phase(phase_id, now)` d'après `Scoring.phase_starts`. Une seule instance, créée à la tirette par le `MatchManager` (RG H.2).

### 3.2 `Watch[T]` — `ports/watch.py`

- [x] Dernière valeur + notification : `set(v)`, `get() -> T | None`, `async wait_next(timeout)`, `async wait_for(predicate, timeout)`. Timeouts comptés sur la `Clock` (ADR 0010).

### 3.3 `MotionPort`

- [x] Types dans `domain/motion.py` (ADR 0008, ADR 0010), copies en SI des messages de l'ADR 0003 : `MoveCommand` (`kind` : `MoveKind` `ROTATE_BY`, `ROTATE_TO`, `STRAIGHT`, `GOTO`, `PUSH_UNTIL_BLOCKED` ; `x`, `y`, `theta`, `distance`, `max_speed` et `max_accel` des translations, 0 = limite réglée ; `reverse` et `has_heading` d'un `GOTO`), `MotionState` (`MOVING`, `ARRIVED`, `BLOCKED`, `STOPPED`), `MotionStatus` (`move_id`, `state`, `pose`, `v`, `omega`, `vbat`, `teensy_time`, `boot_id`, `heartbeat` et les drapeaux `configured`, `emergency_stop`, `heartbeat_lost`, `vbat_missing`, `estop_sensor_missing`, `trace_running`), `StopMode` (`SMOOTH`, `URGENT`).
- [x] `MotionPort` : `async move(cmd) -> MotionStatus` (`move_id` attribué par le port, jamais 0), `async stop(mode)`, `async set_max_speed(max_speed) -> bool` (renvoi du `GOTO` en cours, ADR 0003), `async heartbeat()`, `async reset_pose(pose)`, `status() -> Watch[MotionStatus]`, `link_ok()`. Contrat dans l'ADR 0010 : un mouvement à la fois, annuler `move()` arrête le robot, `stop` n'attend jamais la Teensy.

### 3.4 Autres ports

- [x] `ActuatorPort` : `async command(actuator_id, position_name, timeout) -> ActuatorResult` (`DONE`, `BLOCKED`, `TIMEOUT`), `async release_all(final)` (`final` verrouille le port comme `stop(URGENT)`, ADR 0011), `state(actuator_id)`, `sensor(name) -> Watch[bool]`.
- [x] `LidarPort` : `tracks() -> Watch[TrackSet]` ; `Track(id, center, radius, velocity, confirmed)` et `TrackSet` dans `domain/world.py` (ADR 0008).
- [x] `RemoteVisionPort` : `observations() -> Watch[RemoteObservations]`, `async send(event)` (types provisoires, ADR 0011).
- [x] `StartSwitchPort` : `inserted()`, `async wait_pulled() -> float` (instant du premier front, `t0` du match, ADR 0011).
- [x] `TelemetryPort` : `publish(topic, msg)` non bloquant, jeté si personne n'écoute.
- [x] BAU lu via `MotionStatus.emergency_stop`, pas de port séparé.
- [x] `Ports` : dataclass qui regroupe tous les ports, horloge comprise (`ports/__init__.py`, ADR 0011).

### 3.5 Faux matériel — `adapters/fake/`

- [x] `FakeMotion` : exécution idéale avec une durée calculée (vitesse, accélération), limites ramenées aux réglages comme sur la Teensy (ADR 0003) ; scénarios injectables : blocage après x m, Teensy muette, redémarrage, BAU.
- [x] Tests de contrat du `MotionPort` (ADR 0010), communs à `FakeMotion`, `SimMotion` (11.2) et à l'adaptateur Teensy (15.1) : annuler `move()` arrête le robot, second `move()` refusé, `stop()` et `heartbeat()` sans exception même lien mort, `stop(SMOOTH)` freiné à `MAX_ACCEL` réglé quel que soit le `max_accel` du mouvement, `stop(URGENT)` définitif (enregistré avant le premier `await`, heartbeat maintenu), `set_max_speed()` qui ralentit un `GOTO` sans l'arrêter et ne relance jamais un mouvement arrêté, `reset_pose()` refusé robot en mouvement.
- [x] `FakeActuators` : durées fixes, taux d'échec réglable.
- [x] `FakeLidar` : pistes scriptées dans le temps.
- [x] `FakeStartSwitch` : `pull()` déclenché par le test.
- [x] Fixtures pytest `ports`, `clock`, `arena`, `strategy` dans `tests/conftest.py` (édition `_template`), avec `FakeRemoteVision` et `FakeTelemetry`.

---

## 4. Brain — modèle du monde

- [x] `Source(StrEnum)` : `ODOMETRY`, `LIDAR`, `REMOTE`, `STRATEGY`, `CONFIG`.
- [x] `Observed[T]` (5.5) : `value`, `stamp`, `source`, `age(now)`, `is_fresh(now, ttl)`.
- [x] `ElementState` générique : `present`, `taken`, `placed_at`, `carried_by_us`, `confidence`, `tags` (ADR 0012).
- [x] `WorldSnapshot` (`domain/world.py`, comme tout le modèle du monde, ADR 0008) : `t`, `robot_pose`, `robot_velocity`, `opponents`, `our_elements` et `seen_elements` lus par `element(id)`, `our_constructions`, `carrying`, `remote`, `lidar_alive`, `remote_alive` (ADR 0012).
- [x] `WorldModel`, seul à écrire : `update_odometry`, `update_tracks`, `update_remote`, `mark_element`, `add_construction`, `snapshot(now)` en O(1). Pas de lecture d'horloge : chaque mise à jour porte sa date, le snapshot reçoit l'heure. Un snapshot n'est jamais modifié après coup (nouvelles collections à chaque mise à jour).
- [x] Durées de vie dans `robot.json` (pistes lidar 0,3 s, calcul déporté 0,3 s, éléments vus 2 s, historique d'odométrie 2 s) : section `world`, décodée par `app/config.py` (ADR 0012).
- [x] Règles de fusion explicites : lidar pour l'évitement, calcul déporté pour identifier les robots (`Track.confirmed`, 16.2) et l'état des éléments (vue fraîche et plus récente que notre état, ADR 0012). Lien tag → élément : voir les Points à valider.
- [x] Historique d'odométrie sur 2 s, `pose_at(t)` par interpolation (8.3), sans extrapolation : `PoseHistory`, réutilisable par `dvb-lidar`.
- [x] Tests : vieillissement, snapshot non modifié après une mise à jour, interpolation.

---

## 5. Brain — navigation

### 5.1 Carte de navigation — `domain/navmap.py`

- [x] Obstacles statiques depuis `Arena` : bordures, `FORBIDDEN`, `EXCLUSIVE_OPPONENT`, éléments fixes (zones `OBSTACLE`), éléments encore en place selon notre état, nos constructions (ADR 0013).
- [x] Gonflage `shapely.buffer(robot_radius + margin)`, marge de 20 mm dans la config (8.1). Coins coupés par une tangente, disques circonscrits : jamais moins que le jeu (ADR 0013).
- [x] Espace libre = table réduite du rayon du robot, plus la marge (ADR 0013).
- [x] Obstacles dynamiques : un disque gonflé par piste adverse.
- [x] Zones interdites conditionnelles de `MatchRules.forbidden_zones(side, world)` : le planificateur les reçoit, le `Navigator` (5.4) les lui passe ; leurs règles s'écrivent en 7.2.

### 5.2 Planificateur — `domain/planner.py`

- [x] Nœuds : sommets des obstacles gonflés simplifiés, départ, arrivée.
- [x] Arêtes : segment entièrement dans l'espace libre (tester les cas de tangence).
- [x] Partie statique précalculée ; recalcul seulement quand `our_constructions` ou les éléments en place changent (ADR 0013).
- [x] A\* (`heapq`), heuristique euclidienne, coût = longueur + pénalité par virage (réglable).
- [x] Départ dans un obstacle gonflé → projection sur le bord libre le plus proche ; arrivée dans un obstacle → `NoPath` avec la raison.
- [x] `Path` : points, longueur, `estimated_duration(speed, accel, rot_speed)`.
- [x] Tests Hypothesis : aucun segment ne coupe un obstacle ; chemin trouvé quand une grille fine en trouve un.
- [ ] Benchmark sur la table 2027 avec 2 adversaires, objectif < 10 ms sur la Pi 5 ; sinon `asyncio.to_thread` (8.2). Écrit (`editions/cdr_2027/tests/test_navigation.py`) : 1,1 ms par requête et 2,0 ms par recalcul de la partie fixe sur Mac ; reste la mesure sur la Pi.

### 5.3 Chemin → mouvements — `domain/motion_plan.py`

- [x] `moves_along(path, heading, mode, theta, max_speed, settings)` : un `GOTO` par point après le départ, `REVERSE` selon le mode, `HAS_HEADING` au dernier point si `theta` est donné ; un chemin réduit au départ donne `ROTATE_TO theta` ou rien (9.4, ADR 0003, ADR 0010, ADR 0014).
- [x] Mode `reverse` : seule la dernière ligne droite recule, coupée à `reverse_max_distance` de la cible si elle est plus longue (ADR 0014).
- [x] Mode `auto` : marche arrière seulement sous `reverse_max_distance`, lignes reculées à la suite comprises, et si le gain de rotation dépasse `reverse_min_gain`, rotation vers la ligne suivante ou le cap final comprise (ADR 0014).
- [x] Vitesse de marche arrière plafonnée à `reverse_max_speed` (lidar 270°, rien derrière) ; une `max_speed` qui n'est pas > 0 est refusée.
- [x] Tests par table de cas, et Hypothesis : aucun recul d'affilée plus long que `reverse_max_distance` ni plus rapide que `reverse_max_speed`.

### 5.4 Service `Navigator` — `services/navigator.py`

- [x] `async go_to(target, deadline) -> NavResult` (`ARRIVED`, `BLOCKED_BY_OPPONENT` à partir de 6.3, `NO_PATH`, `TIMEOUT`, `MOTION_FAULT`) ; `deadline` finie, en secondes sur la `Clock`, `ValueError` sinon (ADR 0014).
- [x] Envoi des `MoveCommand` un par un, vérification de la tolérance en position et en angle à l'arrivée (9.3) ; hors tolérance, une seule correction, puis `MOTION_FAULT` (ADR 0014).
- [x] Attentes bornées sur la `Clock` par `until` (`ports/deadline.py`), tiré de `Watch._next`, jamais par `asyncio.timeout` ni `asyncio.wait_for`, que `FakeClock` ne fait pas avancer (ADR 0010, ADR 0014).
- [x] Cible absolue conservée lors d'une replanification ; pose lue dans le `MotionPort`, une fois le robot immobile (ADR 0014).
- [x] Planification par `Planner.plan` avec les pistes adverses du `WorldSnapshot` et `MatchRules.forbidden_zones(side, world)` ; `Planner.updated(world)` avant chaque planification (ADR 0013).
- [x] `push_until_blocked(distance, deadline)`, distance signée, recul court et lent, et `recalibrate(border, max_error, deadline)` par l'arrière : `RESET_POSE` avec la coordonnée et l'angle de la bordure, l'autre coordonnée gardée (architecture 7.2) ; statut autre que `MOVING` attendu avant `reset_pose` (ADR 0010, ADR 0014) ; pose contrôlée au contact (ADR 0021).
- [x] Tests avec `FakeMotion` et `FakeClock`.

---

## 6. Brain — évitement

### 6.1 Zone de sécurité — `domain/safety_zone.py`

- [x] `stopping_distance(v, decel, reaction_time)` = v · t + v² / (2 · décel), t ≈ 0,13 s (8.4) ; zone prise au pire cas, à la vitesse |v| + décel · t, avec t = 0,18 s qui compte aussi l'âge du statut moteur (ADR 0015).
- [x] Rectangle devant le robot dans le sens de marche (largeur robot + marge, longueur arrêt + marge).
- [x] Cercle de rayon `robot_radius + margin` pendant une rotation sur place.
- [x] Mode réduit près d'un élément ou de nos constructions : zone raccourcie et vitesse réduite, jamais supprimée ; automatique dès qu'une de ces empreintes touche la zone d'anticipation (ADR 0015).
- [x] Masquage des pistes sur nos constructions (+ quelques cm).
- [x] Tests : v = 0,3 m/s → ≈ 85 mm et v = 0,5 m/s → ≈ 190 mm avant marge avec 1 m/s² ; adversaire juste dans / juste hors de la zone.
- [ ] Au départ d'une ligne droite, le statut montre encore v = 0 et la zone n'est que le disque : y ajouter la distance d'arrêt depuis l'arrêt, dans le sens de la ligne à venir seulement, rien pendant une rotation. Le `MotionPort` doit exposer la commande en cours (amende l'ADR 0010 ; avec 15.1). Une bande fixe le long du cap a été écartée : elle tourne avec le robot et le bloque près d'un adversaire garé (ADR 0015).
- [ ] Tests de propriétés (Hypothesis) de la zone de sécurité, par exemple : en ligne droite, une piste touchée à une vitesse l'est aussi à toute vitesse plus grande dans le même sens (relecture de 6.1).

### 6.2 Service `Avoidance` — `services/avoidance.py`

- [x] Tâche à la fréquence des pistes, lecture du snapshot ; pistes du balayage reçu, pose et vitesse du dernier statut moteur (ADR 0015).
- [x] Obstacle dans la zone → `stop(SMOOTH)` immédiat + événement `ObstacleStop`, publié une fois dans `AvoidanceStatus` avant le stop ; le stop est renvoyé tant que le robot roule (ADR 0015).
- [x] Obstacle plus loin sur la trajectoire → vitesse max réduite par `MotionPort.set_max_speed` (renvoi du `GOTO` en cours, ADR 0003, ADR 0010), seulement quand la vitesse plafond change : chaque renvoi remet à zéro la détection de blocage de la Teensy. Le renvoi ne dépasse jamais la `max_speed` du `GOTO` en cours, sinon un recul repartirait plus vite que `reverse_max_speed` (contrat de l'ADR 0014) : le port borne le renvoi et n'envoie rien sans changement ; paliers décidés sur une zone d'anticipation de longueur fixe (ADR 0015).
- [x] Lidar muet depuis 300 ms → arrêt et aucun départ tant qu'il ne revient pas (8.5).
- [x] En profil `match`, la config refuse toute désactivation de l'évitement (désactivation volontaire = disqualification, RG H.4) : aucun interrupteur, un champ inconnu est refusé dans tous les profils (ADR 0015).
- [ ] Lidar intermittent : après un silence, un balayage isolé n'est vu qu'au statut moteur suivant, et le délai de 300 ms repart de là ; un mouvement lancé juste après peut rouler jusqu'à environ 350 ms sans nouveau balayage (relecture de 6.2). Attendre aussi les pistes dans `Avoidance._while_mute`, ou compter le délai depuis l'arrivée du balayage. Rendre en même temps `test_a_move_sent_just_before_the_lidar_is_found_mute_does_not_run_blind` indépendant de l'ordre des minuteurs de `FakeClock`.

### 6.3 Réaction du `Navigator`

- [x] Sur `ObstacleStop` : attente jusqu'à `wait_s` (1,5 s), écourtée dès que la voie est libre (ADR 0015).
- [x] Toujours bloqué → replanification avec l'adversaire en obstacle ; 3 échecs ou pas de chemin → `BLOCKED_BY_OPPONENT`. Adversaires gonflés de la marge de la zone ; sans chemin avant tout arrêt, `NO_PATH` (ADR 0015).
- [x] Jamais de passage en force.
- [x] Scénarios : adversaire qui traverse puis part, adversaire immobile sur la cible, adversaire qui suit le robot ; aussi contournement, trois arrêts et lidar muet, sur `FakeMotion`, `FakeLidar` et `FakeClock`.
- [ ] Un adversaire tout près du robot arrêté, même derrière lui, fait attendre `wait_s` en entier : `way_blocked` regarde le segment depuis la pose, que touche l'adversaire gonflé (relecture de 6.3). Mesurer le temps perdu dans 11.5 et 21.3 ; s'il compte, ne regarder que la voie devant le robot.

---

## 7. Brain — stratégie et règles de l'édition

### 7.1 Registre d'actions

- [x] `ActionRegistry` (socle) : `register(type_name, handler)`, `get(type_name)`, `types()` (ADR 0017).
- [x] Handler : `async (ctx: ActionContext, action: Action) -> ActionResult` ; contexte = actionneurs, navigator, horloge, côté, échéance de l'étape, lecture du monde (`snapshot`) et déclaration des changements (`report`).
- [x] `ActionResult` : `DONE`, `FAILED(reason)`, `SKIPPED(reason)`. Les mises à jour du monde sont déclarées par `ctx.report` au fil de l'action, et appliquées aussitôt : une action annulée a déjà déclaré ce qu'elle a fait (ADR 0017).
- [x] Actions génériques `wait` et `noop` dans le socle.
- [x] `Edition.register_actions(registry)` (ADR 0006) ; le test des stratégies 2027 lit les types d'action dans le registre.
- [x] Actions 2027 dans `editions/cdr_2027/actions.py` avec des séquences plausibles : `pick_stones`, `build_wall`, `build_tower`, `build_gate`, `store_stones`, `raise_grail`, `shoot_balls`. Valeurs provisoires dans `editions/cdr_2027/actions.json` (ADR 0017).
- [ ] Séquences réelles des actions 2027, quand les mécanismes sont figés (attend 14).
- [x] Aucune action ne commande le `MotionPort` : approche et recul passent par `Navigator.straight`, qui attend `lidar_alive` ; l'action choisit elle-même une vitesse basse, car les paliers de l'évitement ne valent que pour un `GOTO` (ADR 0015, ADR 0017).

### 7.2 Garde-fous du règlement — `editions/cdr_2027/rules.py`

- [x] `MatchRules.action_refusal(side, action, world, t) -> str | None` dans le socle, à côté de `forbidden_zones(side, world)` : la règle qui refuse l'action, ou `None`. Remplace `is_action_allowed(action, world, t)` (ADR 0006, ADR 0014, ADR 0018).
- [x] Vol de pierres refusé tant qu'une carrière n'est pas vide, et jamais en détruisant le château adverse (RJ E.1).
- [x] Au plus 3 pierres stockées dans notre cour (RJ E.1).
- [x] Graal porté → interdit de sortir de la cour et des remparts ; Graal adverse jamais déplacé (RJ E.2.b). Un Graal par côté dans `arena.json` (ADR 0018).
- [x] Tirs de boulets refusés avant 85 s (RJ E.4).
- [x] Élément porté au-dessus de 350 mm seulement en zone de construction et dans le château (RG F.3, RJ E.2.b). La hauteur des actionneurs relève de la config des positions (9.1, ADR 0011).
- [x] Un test par règle avec un `WorldSnapshot` construit à la main.

### 7.3 `StrategyExecutor` — `services/strategy_executor.py`

- [x] Boucle : `go_to(move)` → attente `not_before_s` → actions dans l'ordre → étape suivante (9.3).
- [x] `timeout_s` couvre déplacement, attente et actions ; `on_timeout` : `skip`, `abort`, `goto:<id>` (une fois par saut).
- [x] Écarts autorisés sans changer l'ordre : contourner, attendre, sauter une étape impossible (`NO_PATH`, action refusée ou pas `DONE`) ; chaque écart loggé avec sa raison (ADR 0017).
- [ ] Ajuster une position dans sa tolérance quand l'élément est vu décalé (attend 17).
- [x] `BLOCKED_BY_OPPONENT` traité comme un timeout de l'étape.
- [x] Test : la stratégie `homologation` se joue de bout en bout sur le faux matériel, sous la fin de match : 4 étapes sans écart, une tour, fin arrêtée dans la salle du trône (jalon B, avant 8.1 et 9.2).
- [x] Exposition de `current_step`, `progress`, `score_estimate`.

### 7.4 Fin de match — `services/endgame.py`

- [x] Calcul continu du temps de retour (planificateur, `Navigator.path_to`, sans les adversaires) + `end_reserve_s` + une période d'estimation (ADR 0019).
- [x] Temps restant atteint → annulation de l'étape, retour en salle du trône (RJ E.3), puis, une fois arrivé, `release_all(final=False)` et actionneurs rentrés. Le lâcher se fait à l'arrivée et non avant de partir : les pierres ne tombent pas sur le trajet, et le Graal porté garde le robot dans le château (ADR 0019).
- [x] Pose de fin avec l'empreinte entièrement dans la zone (10 pts au lieu de 5, RJ E.3.c), autre pose candidate si la première est occupée.
- [x] Plus rien tenu par un actionneur à la fin (RJ E.1.b, E.2.b).
- [ ] Graal au niveau 4, sur le toit du robot, libre de tout actionneur : séquence à définir avec la méca (attend 14).
- [x] Test : stratégie trop longue → fin dans la zone avant 100 s sur 20 graines.

---

## 8. Brain — match et sûreté

### 8.1 `MatchManager` — `services/match_manager.py`

- [x] `INIT` : attente des liens, vérification du profil `match` et de l'absence de ressource simulée ou désactivée, sauf le calcul déporté (4.5, ADR 0021).
- [ ] `INIT` : envoi des 17 réglages d'asservissement (5.6) à la Teensy moteur, un `SET_CONTROL_PARAMS` par réglage, puis attente de `MotionStatus.configured` (ADR 0003, ADR 0010) : fait et testé sur le faux matériel par `MotionPort.set_control_params`, renvoyés tant que `configured` ne vient pas (ADR 0021). Restent les 17 valeurs dans `config/robot.json` (9.1) et l'adaptateur réel (15.1). `MAX_ACCEL` vaut `control.max_accel_mps2`, la décélération que suppose la zone de sécurité (ADR 0015).
- [x] `CALIBRATING` : recalage contre deux bordures puis `RESET_POSE`, objectif < 30 s (préparation de 3 min, RG H.1) ; robot entièrement dans la salle du trône ensuite (RJ D.3.b). Un nouveau `CALIBRATE` recommence un recalage raté (ADR 0007), et arrête un recalage en cours. Parcours dans `calibration.json` de l'édition (ADR 0021) ; 12,8 s sur le faux matériel, à mesurer sur le robot (21.1).
- [x] Recalage par `Navigator.recalibrate` (ADR 0014) : d'abord un `RESET_POSE` à la pose de départ approchée, `ROTATE_TO` visant un cap absolu ; un contact à plus de `calibration.max_error_mm` de la bordure visée est refusé et la pose n'est pas touchée, un contact contre autre chose (rien n'est vu derrière) faussant la pose (ADR 0021).
- [x] `ARMED` : tirette en place exigée, seul le front « retirée » compte (anti-rebond dans l'adaptateur, 15.3). BAU toléré, sauf à la tirette (RG H.1, ADR 0021).
- [x] `RUNNING` : `MatchClock` créée au front (ADR 0010), envoi du départ au calcul déporté (× 3), lancement de l'exécuteur et de la fin de match : `Endgame.run(executor.run(match), match)`, `END_BUDGET` quand `returning` passe à vrai (ADR 0019). `end_reserve_s` doit couvrir `hard_stop_margin_s` : la fin de match vise la fin du match, le minuteur coupe un peu avant.
- [x] Minuteur de fin indépendant de la stratégie : à 100 s moins `hard_stop_margin_s`, `stop(URGENT)`, `release_all(final=True)`, plus aucune commande (RG H.3 ; −50 pts si le robot bouge encore, RG H.4).

### 8.2 `SafetyMonitor` — `services/safety.py`

- [x] Première tâche du `TaskGroup` (5.3), heartbeat 20 Hz vers la Teensy moteur par `MotionPort.heartbeat()`, maintenu après `stop(URGENT)` (ADR 0010).
- [x] Surveillance : statut absent depuis 300 ms, `boot_id` changé, port série en erreur, BAU, heartbeat perdu vu par la Teensy (`heartbeat_lost`), boucle asyncio en retard de plus de 100 ms.
- [x] Réaction unique : `stop(URGENT)`, `release_all(final=True)` (ADR 0011), `FAULT(reason)` ; jamais de relance automatique d'un match.
- [x] `run_brain` avec `finally` qui tente `stop(URGENT)` et `release_all(final=True)` même si les ports sont morts.
- [x] `SIGTERM` et `SIGINT` → même arrêt propre.
- [x] Tests : exception dans une action, Teensy muette, BAU → `FAULT` et `stop` appelé. Match 2027 complet joué des deux côtés (`editions/cdr_2027/tests/test_match.py`).

### 8.3 Vérifications avant d'armer

- [x] Checks : Teensy moteur, actionneurs, lidar frais, pose recalée, côté choisi, stratégie valide pour ce côté, tirette en place, V_bat du statut au-dessus du seuil, aucune ressource simulée. En profil `match`, refus si le statut signale un capteur absent (`vbat_missing`, `estop_sensor_missing`, ADR 0003).
- [x] Refus d'armer si un check échoue, raison en clair.

---

## 9. Brain — configuration, composition et logs

### 9.1 Configuration — `app/config.py`, `config/robot.json`

- [ ] Schéma msgspec (5.6), qui étend celui de la case 4 (section `world`) : `edition`, `profile`, géométrie du robot (rayon, empreinte, position et hauteur du lidar), numéros de série des deux Teensy (identiques tant qu'il n'y a qu'une carte, ADR 0022), navigation, évitement, durées de vie, asservissement (les 17 champs de `ControlSettings`), actionneurs, réel / simulé / désactivé par sous-système (`Hardware`, ADR 0021). Décodé vers des dataclasses SI de `domain/`, que reçoivent les services (ADR 0008).
- [ ] Chargement au lancement, jamais à l'import.
- [ ] Validations croisées : profil `match` ⇒ tout réel sauf le calcul déporté, évitement actif.
- [ ] Hauteur de chaque position nommée d'actionneur, déclarée dans la config (l'angle d'un servo ne la donne pas) : au-dessus de la hauteur max de `config/match.json` (RG F.3), la config est refusée ; une hauteur inconnue est marquée et refusée en profil `match` (ADR 0011).
- [ ] Erreur lisible qui nomme le champ (`navigation.avoidance.wait_s: expected >= 0, got -1`).
- [ ] Valeurs encore inconnues marquées explicitement, refusées en profil `match` : la liste `provisional` de `config/robot.json` (ADR 0013), et celle de `editions/cdr_2027/actions.json` (ADR 0017), que l'interface `Edition` devra exposer (ADR 0006).
- [ ] Positions rentrées des actionneurs, que la fin de match commande une fois arrivée (ADR 0019) : aucune ne reprend ce qui vient d'être lâché (pince ouverte, RJ E.1.b, E.2.b). La section `endgame` est déjà là (7.4).
- [ ] Vitesse max du robot dans la config : au chargement, vérifier que la zone d'anticipation dépasse la zone d'arrêt à cette vitesse, sinon le robot s'arrête sans avoir ralenti. Avec les valeurs provisoires et r = 212 mm, l'écart s'annule vers 0,63 m/s (ADR 0015).

### 9.2 Composition — `app/main.py`

- [ ] `build_ports(cfg) -> Ports` selon le profil (`match`, `test`, `sim`, `replay`) : seul endroit qui sait quel adaptateur est branché. Les adaptateurs réels s'y ajoutent avec la section 15.
- [ ] Services construits depuis la config, puis `run_brain(ports, safety, match, services)`, écrite en 8.2 (ADR 0021) : `services` reçoit les boucles des adaptateurs, l'évitement, la tâche qui remplit le `WorldModel` et la télémétrie.
- [ ] Tâche qui remplit le `WorldModel` depuis les ports : statuts de `MotionPort.status()` datés sur la `Clock` du brain, pistes du lidar, observations du calcul déporté (ADR 0012).
- [ ] `Avoidance.run()` lancée dans le `TaskGroup` avec la tâche qui copie les pistes dans le `WorldModel`, et `avoidance.status()` passé au `Navigator` (ADR 0015).
- [ ] Édition chargée au lancement par `load_edition(cfg.edition)`, ses actions enregistrées : `ActionRegistry()`, `edition.register_actions(registry)`, `check_strategy(..., action_types=registry.types())` ; les services reçoivent ses morceaux, jamais l'`Edition` (ADR 0006, ADR 0017).
- [ ] Noms d'actionneurs et de positions des actions de l'édition (`gripper`, `lift`, `launcher`…) vérifiés dans la config au lancement ; l'interface `Edition` devra les exposer (ADR 0006, ADR 0017).
- [ ] `StrategyExecutor` et `Endgame` composés : section `endgame`, positions rentrées, `end_reserve_s` de la stratégie, refusé au lancement s'il est sous `hard_stop_margin_s` (ADR 0017, ADR 0019).
- [ ] Commande `dvb-brain --config --profile --strategy --side`.
- [ ] Tirette virtuelle en profil `test` uniquement (4.5).

### 9.3 Logs — `app/logging_setup.py`

- [ ] `logging` standard, format `t | LEVEL | logger | event_id | key=value` (13).
- [ ] Helper `log_event(logger, event_id, **fields)`.
- [ ] Dossier par lancement : `logs/<date>_<side>_<strategy>/` avec `brain.log`, `config.json`, `strategy.json`.
- [ ] `QueueHandler` + `QueueListener` : aucune écriture disque dans la boucle asyncio.
- [ ] Événements obligatoires : étapes (pose visée / atteinte, erreur, durée, raison de sortie), commandes Teensy et réponses, décisions de navigation, changements d'état du match.
- [ ] Événements de l'évitement : chaque `ObstacleStop` (cause, pistes, pose, vitesse, `move_id`), chaque palier envoyé, chaque attente et replanification du `Navigator` avec sa durée. Ils servent à analyser les essais face à un adversaire (21.3).
- [ ] Suppression automatique des plus vieux lancements de profil `test`, jamais de profil `match`.
- [ ] CLI `dvb-logs` : filtre par logger, événement, plage de temps.

---

## 10. Bus local entre processus

- [ ] `packages/common_msgs` : messages msgspec (msgpack) avec `source`, `seq`, `t_ms` (5.2).
- [ ] `zmq.asyncio` PUB/SUB sur `ipc://` pour les flux continus (dernière valeur seulement), REQ/REP pour les commandes du superviseur.
- [ ] Heartbeat de chaque processus toutes les 100 ms.
- [ ] Commandes « Recaler », « Armer » et « Désarmer » vers `MatchManager.request`, qui rend la raison d'un refus ; `MatchManager.status()` publié (ADR 0021).
- [ ] Le brain publie odométrie (historique daté), état du match et télémétrie.
- [ ] Tests d'intégration : deux processus sur le bus, perte d'un éditeur détectée.

---

## 11. Simulation

### 11.1 Monde simulé — `packages/sim`

- [ ] Pas de temps fixe (5 ms), temps simulé ou réel, graine fixée.
- [ ] État : notre robot, adversaires, éléments de jeu (`Edition.sim_elements()`), score estimé.
- [ ] Collisions comptées.
- [ ] `Edition.sim_elements()` : type `SimElements` du socle, implémenté par chaque édition (ADR 0006).

### 11.2 Base roulante simulée

- [ ] `SimMotion` Python implémentant `MotionPort` : trapèze avec les paramètres d'asservissement, bruit d'odométrie, glissement, blocage contre un obstacle, pannes injectables.
- [ ] `set_max_speed` borné à la `max_speed` du `GOTO` en cours, `None` qui la lui rend, rien d'envoyé sans changement ; vérifié par les tests de contrat du `MotionPort` (ADR 0015).

### 11.3 Lidar simulé

- [ ] Raccourci `SimLidarTracks` (pistes vraies + bruit) tant que `dvb-lidar` n'existe pas.
- [ ] Lancer de rayons 270°, fréquence et résolution du TiM561, bruit, trous, coupures.
- [ ] Sortie dans le même format UDP que le container lidar (attend 16.1).

### 11.4 Adversaires et actionneurs

- [ ] Adversaires : `Static`, `RandomWalk`, `Blocker`, `Mirror`, `Scripted(path)`, rayon et vitesse réglables.
- [ ] Adversaire qui évite comme nous (même zone de sécurité, même attente, même replanification), et adversaire qui ne nous évite pas. Avec le premier, deux robots qui s'arrêtent, attendent puis replanifient du même côté peuvent se rebloquer sans fin.
- [ ] Actionneurs : durées de la config, taux de réussite réglable, effet sur les éléments.

### 11.5 Scénarios de match en CI — `tests/scenarios/`

- [ ] Matrice 2 côtés × 4 adversaires × 5 graines pour chaque stratégie de `strategies/`.
- [ ] Assertions : aucune collision, aucune entrée en `EXCLUSIVE_OPPONENT`, arrêt avant 100 s, fin entièrement dans la salle du trône, sortie de zone + une action réussie (RG I.3.b).
- [ ] Scénarios extrêmes en plus de la matrice, repris sur table en 21.3 : adversaire garé sur notre cible, devant la sortie de notre zone de départ, sur notre zone de fin ; adversaire qui nous suit ; adversaire en miroir qui évite comme nous ; adversaire qui fonce sur nous ; lidar coupé en pleine ligne droite. Assertions : aucun contact causé par notre robot (un adversaire qui fonce sur notre robot arrêté n'en est pas un), arrêt avant 100 s, aucune boucle sans fin. Si deux robots qui s'évitent se rebloquent, une attente tirée au hasard est une piste, à décider par ADR.
- [ ] Moins de 2 min en CI ; job obligatoire pour les PR qui touchent `domain/`, `services/` ou `editions/` ; étape `uv run` ajoutée aux contrôles de `review_gate.py stamp` (ADR 0009).
- [ ] Rapport par scénario en artefact CI : points estimés, temps perdu en attentes, nombre d'arrêts et de `BLOCKED_BY_OPPONENT`, par stratégie et par adversaire. Il sert à régler `wait_s`, `max_stops` et les `on_timeout` (7.3) avant les essais sur table (21.3).

---

## 12. Contrats Teensy et usb_com v2

### 12.1 Contrat brain ↔ Teensy moteur — `docs/adr/0003-motion-protocol.md`

Écrit à partir du firmware moteur actuel et des attentes du brain : contrat de `MotionPort` et points à valider de l'ADR 0010. Proposé dans l'ADR 0003 (branche `feat/asservissement-v1`, à approuver) ; le brain le suit déjà (ADR 0010).

- [ ] Contenu exact de `HEARTBEAT`, `MOVE`, `STOP`, `RESET_POSE`, `MOTION_STATUS`, `SET_CONTROL_PARAMS`, `START_TRACE`, `TRACE_SAMPLE`, `TRACE_END` (6.2) : champs, types, unités, IDs.
- [ ] Fréquences : heartbeat 20 Hz, statut 20 Hz à cadence fixe, arrêt de la Teensy après 200 ms sans heartbeat.
- [ ] Sémantique d'un `MOVE` reçu pendant un autre ou pendant le freinage d'un `STOP` (`FakeMotion` le lance une fois le robot arrêté, ADR 0011), et de la vitesse max modifiée en cours de mouvement.
- [ ] `STOP` normal freiné à `MAX_ACCEL` réglé, même valeur que `avoidance.decel` de la zone de sécurité, quel que soit le `max_accel` du `MOVE` en cours (21.1 ; écart 1 relevé par l'ADR 0010).
- [ ] Comportements du firmware écrits dans l'ADR : `STOP` normal sans effet moteurs libres (après un `STOP` urgent, un BAU ou la perte du heartbeat) jusqu'au prochain `MOVE`, `MOVING` jusqu'à la fin du freinage, `MOVE` reçu pendant un freinage lancé une fois le robot arrêté (écart 2 relevé par l'ADR 0010).
- [ ] Propositions de l'ADR 0010 tranchées : ignorer un `MOVE` qui reprend le `move_id` d'un mouvement fini (écart 4), garder la détection de blocage quand un `MOVE` continue le mouvement en cours (écart 5).
- [ ] Redémarrage de la Teensy détectable (`boot_id`) ; Teensy inerte tant qu'elle n'a pas reçu ses réglages.
- [ ] ADR relu et approuvé côté firmware et côté brain avant d'en coder les messages (cases 12.3 et 13.4).

### 12.2 Contrat brain ↔ Teensy actionneurs — ADR dans `docs/adr/`

Écrit à partir des attentes du brain : `ActuatorPort` tel que le décrit la case 3.4, et l'architecture (10).

- [ ] Messages des commandes génériques (10) : servo à un angle, pas-à-pas à une position, sortie tout-ou-rien, lecture de capteur, à partir des messages actionneurs existants (6.2) ; réponses « fini », « bloqué », « timeout » ; sur un timeout, l'actionneur s'arrête où il est (ADR 0011).
- [ ] État et fins de course à 20 Hz, heartbeat et `boot_id` comme la Teensy moteur, posture par défaut sur perte du heartbeat, sauf après un relâchement final : tout reste relâché (ADR 0011).
- [ ] ID des messages actionneurs distincts des ID propres au moteur (ADR 0003) : sur un lien partagé, l'ID dit à quel port va un message. ID communs aux deux cartes (`HEARTBEAT`, `RESET_TEENSY`, `NACK`, `PRINT`, `UNKNOWN_MSG_TYPE`) routés comme le dit l'ADR 0022.
- [ ] ADR relu et approuvé côté firmware et côté brain avant d'en coder les messages (cases 12.3 et 14).

### 12.3 usb_com v2 (C++ et Python)

- [ ] Découpage COBS (`0x00` en fin de message) à la place de la signature de 4 octets (6.2).
- [ ] CRC-16 à la place du CRC-8, même variante des deux côtés, documentée.
- [ ] Trame : `[msg_id u8][payload N][len u8][crc16 u16]` puis COBS puis `0x00`.
- [ ] Index de réception sur 16 bits, contrôle de la taille avant copie.
- [ ] Un seul écrivain côté Python (file asyncio).
- [ ] Plages d'ID inchangées : 0–127 Pi → Teensy, 128–255 Teensy → Pi, 127 = NACK.
- [ ] Nouveaux messages du contrat moteur (case 12.1), dans `messages.h` et `messages.py`.
- [ ] Nouveaux messages du contrat actionneurs (case 12.2), dans `messages.h` et `messages.py`.
- [ ] Teensy reconnue par son numéro de série.
- [ ] Lien partagé : un lien ouvert une seule fois quand les deux ports ont le même numéro de série, chaque message reçu remis au port de son ID ; `NACK`, `PRINT` et `UNKNOWN_MSG_TYPE` traités par le lien lui-même, avec le renvoi du dernier `STOP` moteur de l'ADR 0020 (ADR 0022).
- [ ] CI : vérification que `messages.h` et `messages.py` ont les mêmes ID et tailles.
- [ ] Tests aller-retour Python ↔ C++ (codec compilé sur PC), avec trames abîmées, tronquées et concaténées.

---

## 13. Firmware Teensy moteur — `firmware/teensy_motor`

### 13.1 Bibliothèque de contrôle portable

- [ ] Correcteurs, générateur, odométrie et détection de blocage sans accès matériel, compilés en `teensy41` et `native` (7.1).
- [ ] Bibliothèque `motion_control` sans état partagé avec les actionneurs ni appel vers eux ; broches et timers déclarés dans la config moteur seulement (ADR 0022).
- [ ] Tests `pio test -e native` de chaque brique.

### 13.2 Mesure et commande

- [ ] Broches de `include/config.h` alignées sur la carte logique V3 (codeurs, PWM, DIR, BAU, V_bat) : celles de `feat/asservissement-v1` ne sont pas celles de la carte (ADR 0022, Points à valider).
- [ ] Activation des drivers par `MOT_EN` (broche 12 de la V3, tirée à la masse sur la carte), absente du firmware actuel ; niveau actif à confirmer (Points à valider).
- [ ] Lecture des roues codeuses AMT102-V par les décodeurs de quadrature de la Teensy.
- [ ] Commande PWM + DIR à 30–40 kHz, en tension, compensée par V_bat mesurée.
- [ ] Deux PI de vitesse de roue.
- [ ] P + anticipation sur distance et angle, répartition sur les roues.
- [ ] Générateur de trapèze pour chaque mouvement.
- [ ] Deux positions : parcours depuis le début du mouvement (boucles) et position absolue (recalée par `RESET_POSE`, éventuellement `CORRECT_POSE` plus tard).
- [ ] Détection de blocage remontée dans le statut.
- [ ] Mouvements : tourner (angle ou cap), avancer / reculer, aller à un point, pousser jusqu'au blocage, avec identifiant et statut.

### 13.3 Sûreté

- [ ] Arrêt (décélération) après 200 ms sans `HEARTBEAT`, géré par le module moteur comme s'il était seul sur sa carte, y compris sur la carte combinée (ADR 0022).
- [ ] `STOP` normal par le générateur, `STOP` urgent : commande et intégrateurs à zéro.
- [ ] Robot inerte tant que les réglages n'ont pas été reçus ; drivers à l'arrêt tant que le programme n'a pas démarré (R8).
- [ ] Détection du BAU (R2), commande et intégrateurs à zéro, état remonté dans `MOTION_STATUS`.
- [ ] Identifiant de démarrage (`boot_id`) dans le statut.

### 13.4 Communication et réglage

- [ ] `MOTION_STATUS` à fréquence fixe (≥ 10 Hz), indépendante des tours de `loop()`.
- [ ] `SET_CONTROL_PARAMS` : gains et paramètres du générateur à chaud.
- [ ] `START_TRACE` (échelon de tension en boucle ouverte ou de consigne en boucle fermée), `TRACE_SAMPLE`, `TRACE_END` avec les réglages réellement utilisés.
- [ ] Messages `PRINT` réservés au debug, désactivables.

### 13.5 Teensy virtuelle

- [ ] Bibliothèque de contrôle (case 13.1) compilée en `native`, sur un pseudo-terminal (`pty`), avec le vrai protocole (case 12.3) et le watchdog (12.1).
- [ ] Option « débrancher » : couper le pseudo-terminal à la demande, pour tester la perte du lien (case 15.1).
- [ ] Même découpage que les firmwares : module moteur et module actionneurs, sur un même pseudo-terminal en mode combiné, sur deux en mode séparé (ADR 0022, attend 14).

---

## 14. Firmware Teensy actionneurs — `firmware/teensy_actuators`

- [ ] Commandes génériques seulement : servo à un angle, pas-à-pas à une position, sortie tout-ou-rien, lecture de capteur (10).
- [ ] Bibliothèque `actuators` sans état partagé avec le moteur ni appel vers lui ; broches et timers déclarés dans la config actionneurs seulement. Toute information croisée (fin de course pendant un calage, BAU, V_bat, arrêt à 100 s) passe par le brain (ADR 0022).
- [ ] Servos avec rampes, pas-à-pas générés par timer (TeensyStep par exemple), aucun `delay()`, rien qui bloque `loop()` plus de quelques millisecondes : sur la carte combinée, un blocage de plus de 200 ms fait perdre le heartbeat à la base roulante (ADR 0022).
- [ ] Bus des servos STS : chaque lecture a un timeout court, jamais d'attente sans fin d'une réponse (ADR 0022).
- [ ] Prise d'origine au démarrage et après un BAU.
- [ ] Butées logicielles, dont la hauteur de 350 mm (RG F.3).
- [ ] Posture par défaut sur perte du heartbeat (`hold` ou `release` par actionneur), sauf après un relâchement final : tout reste relâché (ADR 0011).
- [ ] État et fins de course remontés à 20 Hz.
- [ ] Heartbeat et `boot_id` comme la Teensy moteur, gérés par le module comme s'il était seul sur sa carte (ADR 0022).
- [ ] Tests `native` de la logique de séquencement.

---

## 15. Brain — adaptateurs réels

### 15.1 Teensy moteur — `adapters/teensy/motion.py`

- [ ] Lecture asynchrone (`pyserial-asyncio-fast`) au-dessus d'usb_com v2, un seul écrivain.
- [ ] Port trouvé par numéro de série (`/dev/dvb-motor`), reconnexion automatique ; un lien perdu en match reste un `FAULT`.
- [ ] Lien série injecté par `app/` : partagé avec l'adaptateur des actionneurs quand les deux numéros de série de la config sont identiques, propre sinon (ADR 0022). L'adaptateur de l'ADR 0020 (branche `feat/teensy-virtuelle`) ouvre aujourd'hui son port lui-même.
- [ ] Conversion des types du brain (`MoveCommand`, `MotionStatus`) vers les messages de l'ADR 0003 dans cet adaptateur et nulle part ailleurs : ID, octet de drapeaux, `float`.
- [ ] `move()` : `move_id` attribué sur 16 bits, qui boucle sans repasser par 0, `Future` résolu par le `MOTION_STATUS` correspondant ; `set_max_speed()` renvoie le `GOTO` en cours avec le même `move_id` ; `reset_pose()` confirmé à la précision du fil près (`float`, θ modulo 2π).
- [ ] `PRINT` → `brain.log` sous `hardware.teensy`.
- [ ] Tests contre la Teensy virtuelle sur `pty` (case 13.5), trames abîmées et débranchement compris ; tests de contrat du `MotionPort` (3.5).
- [ ] `set_max_speed` borné comme dans `FakeMotion`, vérifié par les tests de contrat (ADR 0015) ; commande en cours exposée, pour la bande de départ orientée de 6.1.

### 15.2 Teensy actionneurs — `adapters/teensy/actuators.py`

- [ ] Commandes par nom traduites via `robot.json` (positions nommées, vitesses, limites).
- [ ] Même lien injecté qu'en 15.1 (ADR 0022). La perte du lien actionneurs reste traitée à part (posture par défaut, actions abandonnées, ADR 0021), même quand les deux liens tombent ensemble.
- [ ] `link_ok()` faux quand la carte ne répond plus, même port ouvert : sinon le robot s'arme sans ses actionneurs (8.3, ADR 0021).
- [ ] Hauteur (RG F.3) : le port ne reçoit ni pose ni zone ; positions nommées au-dessus de 350 mm refusées au chargement de la config (9.1), règle selon la zone dans `MatchRules` (7.2), avant l'appel (ADR 0011).
- [ ] Mode réglage : position libre puis « enregistrer comme `<nom>` » dans la config.

### 15.3 Tirette et LED — `adapters/gpio.py`

- [ ] `gpiozero` avec la pin factory `lgpio` (RPi.GPIO ne fonctionne pas sur la Pi 5).
- [ ] Anti-rebond 50 ms, lecture seulement en `ARMED`.
- [ ] Banc d'essai : 50 retraits de tirette, aucun faux départ, latence front → `RUNNING` loggée.

### 15.4 Lidar et calcul déporté côté brain

- [ ] Adaptateur `LidarPort` abonné aux pistes de `dvb-lidar` sur le bus.
- [ ] Adaptateur `RemoteVisionPort` abonné à `dvb-net`.

### 15.5 Passage à deux Teensy

Quand les shields moteur et actionneurs sont prêts (élec, ADR 0022).

- [ ] Firmwares moteur seul et actionneurs seuls flashés chacun sur sa carte (attend 13 et 14).
- [ ] Deux numéros de série dans `config/robot.json` (9.1) et dans les règles udev (attend 20).
- [ ] Tests de contrat des deux ports rejoués sur la Teensy virtuelle en mode séparé (13.5), puis sur table.

---

## 16. Lidar

### 16.1 Container — `lidar_driver/`

- [ ] Image Docker Ubuntu + ROS 2 + pilote du TiM561, construite de façon reproductible (versions figées).
- [ ] Export UDP local de chaque balayage, daté de l'instant de la mesure (`header.stamp`), dans une horloge comparable à celle du brain.
- [ ] Angles calculés depuis `angle_min` et `angle_increment` du `LaserScan`.
- [ ] Format binaire documenté (en-tête + tableau float32) plutôt que du JSON.
- [ ] Ports UDP sans conflit entre l'émetteur et le récepteur.
- [ ] Politique de redémarrage Docker, temps de démarrage mesuré (prêt avant la fin de la checklist).
- [ ] CPU du container mesuré sur la Pi.

### 16.2 Processus `dvb-lidar` — `packages/lidar`

- [ ] Réception et décodage UDP.
- [ ] Placement de chaque balayage avec `pose_at(t_mesure)` (historique d'odométrie du bus).
- [ ] Pipeline numpy vectorisé (8.3) : filtrage hors table, sur notre robot, sur les éléments fixes et nos constructions ; regroupement ; centre et taille ; suivi (naissance après 2 balayages, disparition après 0,5 s).
- [ ] Confirmation des pistes par les tags ArUco adverses du calcul déporté (1–5 ou 6–10, RG G.6).
- [ ] Publication des `TrackSet` sur le bus.
- [ ] Enregistrement de balayages réels sur la table (robot immobile, adversaire qui passe) pour le rejeu en CI (12.2).
- [ ] Test de rejeu : mêmes adversaires détectés sur les enregistrements.

---

## 17. Calcul déporté — `packages/net`

- [ ] Réception UDP broadcast des observations ArUco datées, rejet des paquets trop vieux ou désordonnés (`seq`).
- [ ] Envoi UDP : couleur, départ du match (× 3), pose estimée à 10 Hz. Le `MatchManager` envoie déjà le départ (`MatchStarted`) ; aucune case n'envoie encore la couleur (`SideChosen`) ni la pose.
- [ ] Publication sur le bus.
- [ ] Observations → `WorldModel.mark_element(..., REMOTE)` : quel tag sur quel élément, une fois le format validé (ADR 0012).
- [ ] chrony sur la Pi, serveur NTP pour le calcul déporté.
- [ ] Format des messages documenté dans un ADR commun aux deux dépôts.

---

## 18. Superviseur — `packages/supervisor`

- [ ] FastAPI + uvicorn (1 worker) : `/api/brain/{start,stop,status}`, `/api/logs`, `/api/config`, `/api/strategies`, `/ws/telemetry`.
- [ ] Lancement du brain via `dvb-brain@<profil>.service`, jamais en sous-processus direct.
- [ ] Pont bus → WebSocket en msgpack, 30 Hz max, messages jetés si le navigateur est lent.
- [ ] Robot armé = API en lecture seule, sauf « désarmer » (4.3).
- [ ] Téléop : commande renouvelée toutes les 200 ms, sinon arrêt.
- [ ] Modèles Python → JSON Schema → types TypeScript générés en CI.
- [ ] `CPUQuota` dans l'unité systemd.

---

## 19. Dashboard — `dashboard/`

### 19.1 Socle

- [ ] React + TypeScript strict + Vite + Zustand, pnpm, ESLint, Vitest.
- [ ] Client WebSocket typé, reconnexion automatique, bandeau « déconnecté ».
- [ ] Bandeau permanent : état du match, ressources simulées, erreurs.
- [ ] Composant `TableView` en Canvas 2D dessiné depuis `arena.json`.
- [ ] Build en CI ; seul `dist/` va sur la Pi.

### 19.2 Écrans, dans cet ordre

- [ ] Match (téléphone) : côté, stratégie, checklist, bouton Armer, chrono, étape en cours, raison du dernier `FAULT`. Utilisable à une main en moins de 10 s.
- [ ] Carte live : robot, trajet prévu, étape, points lidar, pistes adverses et leur âge, éléments, zones interdites.
- [ ] Logs : direct, filtres, liste des lancements, téléchargement, suppression.
- [ ] Santé : appareils (dernier message, latence, version firmware), processus et container (CPU, mémoire, latence de boucle), température, disque, Wi-Fi, commit installé.
- [ ] Test / téléop : commandes unitaires, enchaînements, pavé directionnel « maintenir pour bouger ».
- [ ] Asservissement : courbes uPlot consigne / mesure, lancement d'essais, gains à chaud puis sauvegardés, export CSV (attend 12.1).
- [ ] Configuration : édition validée côté serveur, réel / simulé / désactivé.
- [ ] Maintenance : flasher les Teensy (`teensy_loader_cli`), redémarrer les services, éteindre la Pi.
- [ ] Stratégies (9.6) : édition sur carte, trajet par le vrai planificateur, alertes, frise 100 s avec 85 s et réserve, symétrie, simulation accélérée, « jouer à partir de cette étape », enregistrement validé.

---

## 20. Déploiement sur la Pi — `deploy/`

- [ ] Raspberry Pi OS, Python 3.14 installé par uv.
- [ ] Unités systemd : `dvb-supervisor` (`Restart=always`), `dvb-brain@.service`, `dvb-lidar`, `dvb-net`, container lidar ; `Nice=-5` pour brain et lidar.
- [ ] nginx : sert `dist/`, relaie `/api` et `/ws`.
- [ ] Règles udev : `/dev/dvb-motor`, `/dev/dvb-act` par numéro de série ; tant qu'il n'y a qu'une carte, les deux désignent la même (ADR 0022).
- [ ] NetworkManager : client Wi-Fi 6E (WPA3-SAE), point d'accès 5 GHz atelier, profil Internet activé à la main (4.4).
- [ ] Avahi pour `dvb.local`.
- [ ] Script `deploy/install.sh` idempotent.
- [ ] Mise à jour du code à la main par `git pull`, jamais depuis le dashboard.

---

## 21. Intégration, homologation, compétition

### 21.1 Mesures sur table

- [ ] Décélération réelle de `stop(SMOOTH)` → `control.max_accel_mps2` (ADR 0015).
- [ ] Réglages de l'évitement : temps de réaction (lidar et âge du statut), distance d'arrêt réelle à 0,3 et 0,5 m/s comparée à la zone, marges, paliers, zone d'anticipation, masquage, limite au départ d'une ligne droite (Points à valider, ADR 0015) ; chaque valeur mesurée sort de `provisional`.
- [ ] Dérive d'odométrie sur un parcours de 100 s → décision sur les recalages en cours de match (ADR).
- [ ] Temps de planification et CPU par processus sur la Pi (< 50 % au total, aucun cœur > 80 %).
- [ ] Temps du recalage automatique (< 30 s).
- [ ] Ce que voit le lidar à sa hauteur : murs, tours, portes, PAMI, pierres.

### 21.2 Homologation (RG I.3)

- [ ] Stratégie `homologation` : sortie de zone, une action validée, en 100 s, sans adversaire (RG I.3.b).
- [ ] Évitement démontré : obstacle posé devant le robot, arrêt puis reprise ou contournement.
- [ ] Minuterie démontrée : tout s'arrête à 100 s, actionneurs compris (RG H.3).
- [ ] Démarrage par cordon d'au moins 500 mm qui ne reste pas attaché au robot (RG F.6).
- [ ] BAU testé à chaque essai.

### 21.3 Essais face à un adversaire

Les valeurs de l'évitement et la réaction du `Navigator` (attendre 1,5 s, replanifier, abandonner au 3e arrêt) sont des choix de départ, pas des réglages éprouvés (ADR 0015). Ces essais montrent comment le robot réagit face à un adversaire qui gêne, y compris exprès, et combien de points il marque quand même. Un évitement qui ne protège pas coûte 30 points (RG H.4) ; un évitement qui arrête trop souvent coûte des actions.

- [ ] Adversaire d'essai : un second robot téléguidé, ou à défaut un obstacle de la taille d'un robot adverse déplacé à la main ; des PAMI adverses ensuite. Ce que le lidar en voit dépend de sa hauteur (Points à valider).
- [ ] Rejouer sur table les scénarios de 11.5, puis des cas extrêmes : adversaire garé sur notre chemin, sur notre cible, devant la sortie de notre zone de départ, sur notre zone de fin ; adversaire qui nous suit, qui joue en miroir, qui nous bloque exprès, qui nous pousse ou fonce sur nous ; adversaire qui surgit tout près, sur le côté ou derrière, hors du champ du lidar (270°) ; adversaire garé tout contre le robot au départ d'une ligne droite (limite de l'ADR 0015).
- [ ] Pour chaque essai, depuis les logs (9.3) et la Carte live : distance d'arrêt réelle, plus petite distance à l'adversaire, contact ou non, arrêts inutiles (sur nos constructions, les éléments, les bordures), temps perdu, issue (`ARRIVED`, contournement, `BLOCKED_BY_OPPONENT`), points marqués.
- [ ] Robot bloqué longtemps : vérifier qu'il ne boucle pas sans fin entre arrêt, attente et replanification, d'une étape à l'autre, et que la fin de match (7.4) le ramène encore à temps. Les arbitres peuvent arrêter un match où les robots sont bloqués, si les deux équipes sont d'accord (RG H.3).
- [ ] Ajuster d'après les résultats : réglages de l'évitement dans la config, retirés de `provisional` une fois mesurés ; `wait_s` et `max_stops`, qui ne sont pas dans `provisional` et que rien d'autre n'oblige à revoir ; `on_timeout` et ordre des étapes de chaque stratégie (7.3). Une règle de réaction qui change amende l'ADR 0015.
- [ ] Décider si la stratégie doit s'adapter à l'adversaire pendant le match, par exemple ne plus revenir vers une zone où il a déjà bloqué le robot deux fois. Si oui : ADR, puis case en 7.3. Une adaptation ne doit jamais viser à gêner l'adversaire : « nuire sans construire » est de l'anti-jeu, 50 à 100 points de pénalité (RG H.4). Un adversaire qui nous bloque exprès peut l'être aussi, mais l'arbitre en décide : il faut s'y préparer.

### 21.4 Entraînement

- [ ] Trois stratégies prêtes : `homologation`, une principale, une prudente.
- [ ] Chaque match de test rejoué sur la Carte live, écarts notés et corrigés.
- [ ] Fiche « jour de match » : préparation en 3 min (RG H.1), procédure en cas de `FAULT`, rôle de chacun.

### 21.5 Avant la coupe

- [ ] Gel de `main` une semaine avant, `hotfix/*` seulement.
- [ ] Tag Git de la version de coupe, commit affiché dans l'écran Santé.
- [ ] Image de la carte SD et copie du dépôt sur une clé USB.

---

## Points à valider

Chaque point bloque les cases indiquées.

| Point à valider | Cases bloquées |
| --- | --- |
| Unités sur le fil USB : SI (m, rad, m/s) ou unités Teensy (cm, cm/s) avec conversion dans l'adaptateur. Proposé : SI (ADR 0003, à approuver) | 12.1, 12.3, 15.1 |
| Types des champs des messages : `float` ou `double`. Proposé : `float` (ADR 0003, à approuver) | 12.1, 12.3 |
| Variante exacte du CRC-16. Proposé : CRC-16/CCITT-FALSE (ADR 0003, à approuver) | 12.3 |
| Comportement d'un `MOVE` reçu pendant un autre, et vitesse max modifiable ou non en cours de mouvement. Proposé dans l'ADR 0003, à approuver | 12.1, 6.2 |
| Écarts entre l'ADR 0003 et le firmware de `feat/asservissement-v1`, relevés par l'ADR 0010 : le `STOP` normal freine avec l'accélération du `MOVE` en cours et non à `MAX_ACCEL` réglé (zone de sécurité trop courte) ; comportements du firmware que l'ADR 0003 n'écrit pas (`STOP` normal sans effet moteurs libres, `MOVING` jusqu'à la fin du freinage, `MOVE` reçu pendant un freinage lancé une fois le robot arrêté) ; propositions : ignorer un `MOVE` qui reprend le `move_id` d'un mouvement fini, garder la détection de blocage quand un `MOVE` continue le mouvement en cours | 6.2, 12.1, 13.3, 15.1, 21.1 |
| Empreinte réelle du robot en déplacement (rayon du cercle circonscrit, polygone), éléments portés et actionneurs sortis compris : jusqu'à 1400 mm de périmètre déployé (RG F). En attendant, rayon provisoire de 212 mm dans `config/robot.json`, listé dans `provisional` (ADR 0013) | 2.4, 5.1, 6.1, 7.4 |
| Distance du centre du robot (le point que suit la pose de l'odométrie) à sa face arrière, qui pousse contre une bordure au recalage ; face plane et sans actionneur qui dépasse, à confirmer. En attendant, 150 mm provisoires dans `config/robot.json` (`geometry.rear_mm`, ADR 0014) | 5.4, 8.1, 21.1 |
| Réglages provisoires de l'évitement dans `config/robot.json`, listés dans `provisional` : `control.max_accel_mps2` (1 m/s², décélération de `stop(SMOOTH)`), temps de réaction 0,18 s, marges 30 et 10 mm, paliers 0,3 et 0,2 m/s, zone d'anticipation 500 mm, masquage 30 mm (ADR 0015), à mesurer et régler sur table ; la zone d'anticipation doit dépasser la zone d'arrêt à la vitesse max | 6.1, 6.2, 8.1, 9.1, 21.1 |
| Limite de l'évitement au départ d'une ligne droite (ADR 0015) : un adversaire immobile à moins d'environ 49 mm devant le robot n'est vu qu'au balayage suivant ; contact estimé d'environ 7 mm en mode réduit. À mesurer sur table avec la décélération et le temps de réaction réels, jusqu'à la case de la bande orientée | 6.1, 21.1 |
| Signe de `MotionStatus.v` en recul : la zone de sécurité suppose `v` négatif quand le robot recule, et se place alors derrière lui (ADR 0015) | 6.1, 12.1, 15.1 |
| Seuils de marche arrière : longueur max (300 mm), gain de rotation min (45°) et vitesse max (0,2 m/s), provisoires dans `config/robot.json` (ADR 0014), à régler sur table | 5.3, 21.1 |
| Tolérances des étapes de stratégie au moins égales à `POSITION_TOLERANCE` et `ANGLE_TOLERANCE` de la Teensy : la Teensy rend `ARRIVED` dans ses propres tolérances, et la correction du `Navigator` échouerait toujours (ADR 0014) | 5.4, 12.1, 21.1 |
| Position, orientation et hauteur du lidar sur le robot ; ce qu'il voit des éléments en place et de nos constructions, dont dépendent le masquage et le mode réduit de l'évitement (ADR 0015) | 6.1, 9.1, 16.2 |
| Séquences des mécanismes (prise de pierres, construction, Graal, lanceur) ; noms d'actionneurs et de positions des actions 2027 (`gripper` `open`/`closed`, `lift` `low`/`carry`/`high`, `launcher` `armed`/`fire`) et valeurs provisoires de `editions/cdr_2027/actions.json` : approche et sa vitesse (230 mm, pour atteindre un élément depuis une pose hors de l'obstacle gonflé), distance de l'élément tenu (80 mm, dans le rayon du robot, qui compte ce qu'il porte : choix provisoire d'une pince qui tient les éléments dans l'empreinte, à revoir avec la méca ; à la carrière contre la bordure, l'avant du robot ne doit alors pas dépasser 135 mm devant son centre, `hold` + une demi-pierre), délai des actionneurs, levée de transport, nombre de tirs (ADR 0017) | 7.1, 9.1, 14 |
| Poses d'approche de la stratégie `homologation`, provisoires : (2250, 365) face à la carrière `quarry_front_4`, (2500, 710) face à la tour `blue_tower_front_outer`, recalculées pour `approach` + `hold` = 310 mm, hors des pierres gonflées. À revoir avec l'empreinte du robot et les mécanismes | 7.1, 21.2 |
| Graal : taille (cube de 80 mm provisoire ; plus de 60 mm, RJ E.2.b, et moins de 86 mm pour que la pose de fin reste libre), place (coin de la salle du trône contre la bordure du fond), et ordre recalage puis Graal, car le recalage arrière toucherait le Graal (ADR 0018) | 2.4, 7.2, 8.1 |
| Lecture du règlement 2027 par les garde-fous (ADR 0018) : « sans détruire uniquement le château adverse » (RJ E.1.b) lu comme « jamais une pierre de rempart adverse » ; pierre stockée = pierre posée par nous dans la cour, centre hors des remparts ; hauteur au-dessus de 350 mm contrôlée au centre du robot. À faire confirmer (FAQ) et valider avec la méca | 7.2 |
| Fin de match (ADR 0019) : réglages provisoires de la section `endgame` de `config/robot.json` (0,5 m/s, 180 °/s, tolérance 20 mm, période 0,5 s), positions rentrées des actionneurs, qui ne reprennent rien de ce qui vient d'être lâché, pose de fin avec l'empreinte réelle du robot, qui n'est pas un disque. Règlement : les pierres portées, lâchées à l'arrivée dans la salle du trône, sont dans la cour ; comptent-elles parmi les 3 pierres stockées (RJ E.1.b) ? À faire confirmer (FAQ) | 7.4, 9.1, 21.1 |
| Réglages provisoires du match et du recalage dans `config/robot.json` (ADR 0021) : marge d'arrêt `match.hard_stop_margin_s` (0,5 s), face à la durée réelle d'un `stop(URGENT)` lancé à pleine vitesse ; seuil de batterie `match.vbat_min_v` (14,8 V) ; vitesse du recalage (0,3 m/s) et erreur admise au contact (50 mm), face à la précision de la pose à la main ; `PUSH_VOLTAGE` | 8.1, 8.3, 21.1 |
| Ordre de la préparation : recalage, puis Graal et PAMI. Le recalage contre la bordure côté public passe dans notre écurie, où les PAMI sont déposés (RJ E.4.b) ; approche à revoir avec la vraie largeur du robot (ADR 0021) | 8.1, 21.1 |
| Pire retard de la boucle asyncio sur la Pi, en match et avec tous les processus, face au seuil de 0,1 s (`safety.max_loop_lag_s`) : au-dessus, le robot passe en `FAULT` (ADR 0021) | 8.2, 21.1 |
| BAU pressé puis relâché robot armé (ADR 0021) : état des actionneurs au retour de la puissance, odométrie toujours juste si le robot a été poussé, aucun mouvement avant la tirette | 8.1, 8.2, 14 |
| Réglages envoyés à une Teensy qui en a déjà (brain relancé) : `configured` est déjà vrai et ne prouve pas que les nouveaux sont arrivés (ADR 0021) | 8.1, 12.1 |
| GPIO, pull-up et niveau logique de la tirette | 15.3 |
| Tirette, couleur et bouton câblés sur la Teensy de la carte logique V3 (broches 5, 34 et 35), alors que l'architecture lit la tirette sur un GPIO de la Pi (section 6.2). S'ils restent sur une Teensy, leur état doit remonter par un message à ajouter à un contrat, et l'architecture change (ADR 0022) | 12.2, 15.3 |
| Broches de la carte logique V3 relevées sur les Gerbers (ADR 0022), à confirmer sur le schéma : elles diffèrent de `config.h` de `feat/asservissement-v1`. Niveau actif de `MOT_EN`, tiré à la masse sur la carte | 13.2 |
| Niveau logique du bus des servos STS : sur la carte logique V3, il arrive directement sur la broche 1 (TX1) de la Teensy, sans adaptation visible, et la Teensy 4.1 ne tolère pas le 5 V (ADR 0022) | 14 |
| Capacité de la carte logique V3 (2 pas-à-pas, 2 ESC, 1 bus STS, 1 servo 9g, 4 fins de course ; aucune sortie de puissance pour les pompes et électrovannes, seulement 7 broches de réserve : 13 à 17, 36 et 37) face à la liste réelle des actionneurs (ADR 0022) | 9.1, 14 |
| Shields des deux Teensy : répartition des signaux (BAU, V_bat, tirette, fins de course), sorties pour les pompes et électrovannes, délai de fabrication (ADR 0022) | 14, 15.5 |
| Câblage du BAU conforme à R1, R2 et R8 du document d'asservissement | 13.3, 8.2 |
| Variante ROS 2 et pilote du TiM561, résolution angulaire réelle | 11.3, 16.1 |
| Horloge commune container lidar / brain pour l'horodatage des balayages | 16.1, 16.2 |
| Format UDP des échanges avec le calcul déporté, et contenu des observations (tags vus, pose sur la table, instant de l'image ; types provisoires de l'ADR 0011). Le modèle du monde les garde telles quelles ; leur lien avec les éléments (quel tag sur quel élément) en dépend (ADR 0012) | 17 |
| Liste exacte des « aires adverses à accès exclusif » (RG H.4) : le règlement 2027 ne la donne pas explicitement, à faire confirmer (FAQ). Le vol de pierres dans le château adverse (RJ E.1) suppose d'approcher ses remparts, que l'on interdit pour l'instant | 2.4, 5.1, 7.2 |
| Début exact de la phase d'attaque : « entre la 85e seconde et la fin du match » (RJ E.4.b) peut se lire t ≥ 84 s (la 85e seconde commence à 84 s) ou t ≥ 85 s. `scoring.json` dit 85 s pour l'instant ; une action faite avant la phase n'est pas comptée. À faire confirmer (FAQ). `MatchClock` (3.1) lit le début dans `scoring.json` sans trancher | 7.2 |
| Dates de la pré-coupe et de la CDR 2027 | 21.5 |
