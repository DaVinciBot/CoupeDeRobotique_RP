# ADR 0016 — Teensy virtuelle

- **Statut** : proposé
- **Date** : 2026-12-03
- **Cases** : [TODO 13.5](../TODO.md#135-teensy-virtuelle), et les tests de [TODO 15.1](../TODO.md#151-teensy-moteur--adaptersteensymotionpy) qui s'appuient dessus

## Contexte

La case 13.5 demande la bibliothèque de contrôle compilée sur PC, derrière un pseudo-terminal, avec le vrai protocole et le chien de garde, et une option « débrancher ». D'après l'architecture, le robot et la simulation exécutent le même code ([section 7.1](../ARCHITECTURE%20RP%202027.md#71-asservissement)), et le code série du brain est testé tel quel ([section 12.1](../ARCHITECTURE%20RP%202027.md#121-ce-que-simule-dvb-sim)). `FakeMotion` n'a pas de chien de garde : c'est la Teensy virtuelle qui l'a ([ADR 0011](0011-ports-and-fake-hardware.md)). Restaient ouverts :

- comment compiler sur PC un `main.cpp` écrit pour la Teensy ;
- quelle horloge, et que faire quand le PC prend du retard ;
- sur quels systèmes ;
- ce que veut dire « débrancher » ;
- ce que la case 15.1 lira de la carte pour ses tests de contrat (ADR 0011).

## Décision

**Le vrai firmware, sur un faux Arduino.** Le programme compile sans les modifier `src/main.cpp`, la bibliothèque de contrôle, et `com.cpp` et `codec.cpp` d'usb_com. Seuls les en-têtes du matériel changent, dans `firmware/teensy_motor/virtual/include/` :

- `Arduino.h` : port série sur le pseudo-terminal, `millis()` en temps simulé, registre `SCB_AIRCR` ;
- `TimerOne.h`, `Entropy.h` et `util/atomic.h` ;
- `motors_driver.h` : une roue virtuelle qui garde la tension demandée et rend le compte de son codeur.

La traduction des messages par `main.cpp` (`on_move`, préparation du statut…) est donc testée, alors qu'aucun test ne la couvrait.

- **Compilation.** Le programme est compilé par g++ depuis Python (`dvb_sim.virtual_teensy.build`), comme les tests d'usb_com, et non par un environnement PlatformIO : ses tests tournent dans le job `python` de la CI, sans la modifier.
- **Roues simulées.** Ce sont celles de `simulation/plant.h`, avec des valeurs fictives jusqu'à l'identification sur la carte (13.6). Le programme refuse de démarrer si leur diamètre ou leur entraxe diffère de `config.h`. `Plant::apply` reçoit la durée de la période : la plante suit le `LOOP_PERIOD` envoyé par le brain.
- **Ni bordures, ni BAU, ni V_bat.** Une poussée finit `ARRIVED`. Le statut signale `VBAT_MISSING` et `ESTOP_SENSOR_MISSING`, comme le vrai firmware tant que ces broches ne sont pas câblées.

**Temps réel, un seul fil.** À chaque période, les roues avancent de la période écoulée, puis le firmware lit les codeurs et appelle la fonction du timer. `loop()` tourne après chaque période et à chaque octet reçu. Le temps simulé (`millis()`, `time_ms` du statut) avance d'une période à chaque tour.

- **Retard du PC.** Un PC en retard d'une période entière (CI chargée) ne rattrape pas les périodes manquées : le temps simulé attend. Rattraper en rafale ferait traiter d'un coup les heartbeats reçus pendant le retard, puis compter des dizaines de périodes sans heartbeat : le chien de garde se déclencherait à tort. En contrepartie, l'horloge de la Teensy virtuelle prend alors du retard sur l'heure réelle, et un trou de heartbeat qui tombe pendant un retard n'est pas vu. Le fil des tests qui envoie le heartbeat, lui, n'est pas protégé : bloqué plus de 150 ms environ, il déclenche vraiment le chien de garde. C'est la piste à suivre si un test échoue de temps en temps en CI.
- **Ce que la Teensy virtuelle ne montre pas**, à essayer sur la carte (13.6) : les courses entre l'interruption du timer et `loop()` (le timer ne passe jamais au milieu de `loop()`), la durée de l'interruption à 1 ms de période, l'USB réel (un envoi qui bloque `loop()` quand la Pi ne lit pas), les codeurs lus par interruption, le PWM et sa compensation par V_bat.
- **Matchs accélérés.** Ils restent à `SimMotion` (11.2) : avec la Teensy virtuelle, un match dure 100 s.

**Linux seulement.** Le pseudo-terminal (`posix_openpt`) n'existe pas sous Windows : les tests y sont sautés, et on les lance dans WSL. La CI (ubuntu) et la Pi sont sous Linux.

- **Mode brut.** Le côté esclave, celui qu'ouvre le brain, est en mode brut : sans écho, sans édition de ligne, sans octet traduit.
- **Descripteur esclave gardé.** Le programme garde son propre descripteur sur l'esclave. Sans lui, le côté maître échouerait chaque fois que le brain ferme le port.
- **Personne ne lit.** Au-delà de 4 000 octets en attente (environ 5 s de statuts), une trame est jetée entière : le pseudo-terminal n'est jamais plein, donc aucune trame n'est coupée. pyserial vide l'entrée à l'ouverture du port ; un adaptateur qui ne le ferait pas lirait ces vieux statuts, alors que la vraie carte ne garde rien port fermé.

**Pilotage par l'entrée standard.** Le programme reçoit en arguments le chemin du port (le lien symbolique, plus bas) et celui du fichier des octets reçus. Il écrit le chemin du port sur sa sortie standard, puis lit des commandes sur son entrée :

- `unplug` ferme le pseudo-terminal et retire le lien, comme un câble USB arraché : le port du brain passe en erreur (`OSError`, dont `SerialException` hérite), et le firmware continue sans heartbeat, si bien que son chien de garde arrête le robot. Le lien part aussi, parce que le numéro du pseudo-terminal fermé peut être redonné à un autre ;
- `replug` ouvre un nouveau pseudo-terminal derrière le même lien ;
- la fin de l'entrée arrête le programme, qui ne survit donc jamais au processus qui l'a lancé.

`RESET_TEENSY` arrête aussi le programme : le lien est perdu. Le redémarrage avec un nouveau `boot_id` n'est pas simulé.

**Pour la case 15.1** (décrit ici, codé avec elle). Le banc de tests du `MotionPort` (`tests/ports/test_motion_contract.py`) demande ce que la carte a reçu (`received_stops`, `received_heartbeats`, `received_speeds`) et une façon de couper le lien (`kill_link`).

- **Messages reçus.** Le faux `Stream` copie les octets reçus dans un fichier passé en argument au programme, et `VirtualTeensy.received()` les décode avec `FrameDecoder`. `main.cpp` reste intact, et le test lit ce que la carte a vraiment reçu, pas ce que l'adaptateur croit avoir envoyé.
- **Couper le lien.** `kill_link` sera `unplug()`. Le rebranchement, nécessaire à la reconnexion automatique (15.1, [architecture 11.2](../ARCHITECTURE%20RP%202027.md#112-défaillances)), ouvre un nouveau pseudo-terminal derrière un lien symbolique de chemin fixe, hors de `/dev` qui demande les droits root (`replug()`) : l'adaptateur doit donc accepter un chemin de port donné, en plus de la recherche par numéro de série.
- **Heartbeat.** Comme la vraie, la Teensy virtuelle arrête le robot après 200 ms sans heartbeat : le banc en enverra pendant tout le test (le brain le fait à 20 Hz), et `received_heartbeats` comptera à partir d'un instant donné.
- **Vitesse.** La roue droite fictive plafonne à 0,045 × (12 − 1) ≈ 0,495 m/s, sous les 0,5 m/s des tests de contrat : sur cette carte, ils roulent à 0,4 m/s jusqu'aux valeurs identifiées ([ADR 0020](0020-motor-teensy-adapter.md)).

## Alternatives écartées

- **Une socket TCP au lieu du pseudo-terminal** (`socket://` de pyserial), pour tourner sous Windows : c'est un écart à l'architecture (12.1), et le code série du brain ne serait plus celui de `/dev/dvb-motor`. WSL suffit sous Windows.
- **Sortir de `main.cpp` une bibliothèque portable des messages**, partagée par les deux Teensy : ce serait changer un firmware mergé sans essai sur la carte (13.6), sans rien gagner tant que le faux Arduino suffit.
- **Recopier dans la Teensy virtuelle la traduction des messages de `main.cpp`** : deux copies qui divergent, et `main.cpp` resterait sans test.
- **Un environnement PlatformIO `virtual`** : il faudrait `pio` dans le job `python` de la CI, ou un nouveau job.
- **Débrancher en tuant le processus** : aucun rebranchement possible ensuite, et le brain verrait la même chose qu'une carte redémarrée.
- **Un relais Python entre le programme et le pseudo-terminal** : un fil et du retard en plus, pour rien.
- **Rattraper les périodes manquées** : faux déclenchement du chien de garde après un retard du PC (voir plus haut).

## Conséquences

- La case 15.1 teste son adaptateur sur la Teensy virtuelle, tests de contrat du `MotionPort` compris, avec les ajouts ci-dessus.
- Un nouvel appel au matériel dans `main.cpp`, par exemple `digitalRead` le jour où `ESTOP_PIN` sera défini, casse la compilation de la Teensy virtuelle en CI. On l'ajoute alors au faux Arduino, avec de quoi simuler le BAU si un test en a besoin.
- **Point à valider** : ce que fait la vraie Teensy quand on débranche son câble USB. Alimentée seulement par l'USB, elle s'éteint ; alimentée aussi par le robot, elle continue, et son chien de garde arrête le robot comme sur la Teensy virtuelle. À voir avec l'élec.
