# ADR 0020 — Adaptateur de la Teensy moteur

- **Statut** : proposé ; amende l'[ADR 0010](0010-clock-watch-motion-port.md) (`set_control_params` et `current_move` dans le `MotionPort`)
- **Date** : 2026-12-10
- **Cases** : [TODO 15.1](../TODO.md#151-teensy-moteur--adaptersteensymotionpy), et ce qu'elle apporte à [8.1](../TODO.md#81-matchmanager--servicesmatch_managerpy) (envoi des réglages) et [6.1](../TODO.md#61-zone-de-sécurité--domainsafety_zonepy) (commande en cours)

## Contexte

La case 15.1 fixe l'essentiel de l'adaptateur réel du `MotionPort` : lecture asynchrone avec pyserial-asyncio-fast au-dessus d'usb_com v2, un seul écrivain, port trouvé par numéro de série, reconnexion automatique, conversion des types dans l'adaptateur seulement, `move_id` sur 16 bits, `reset_pose` confirmé à la précision du fil, `PRINT` sous `hardware.teensy`, tests sur la Teensy virtuelle et tests de contrat, commande en cours exposée. Le contrat est celui de l'[ADR 0010](0010-clock-watch-motion-port.md), les messages ceux de l'[ADR 0003](0003-motion-protocol.md). Restaient ouverts :

- la partie d'usb_com dont se sert le brain, alors que la classe `Com` lit dans un thread ;
- la valeur du premier `move_id` ;
- ce que fait l'adaptateur d'une trame abîmée et d'un `NACK` ;
- la durée de vie du port, et le sort du `GOTO` en cours quand le lien tombe ;
- comment la Teensy reçoit ses 17 réglages (« méthode du `MotionPort` à ajouter », case 8.1), et sous quelle forme le port expose la commande en cours (case 6.1).

## Décision

**Le codec d'usb_com, pas la classe `Com`.** Le brain utilise `framing.py` et `messages.py` d'usb_com v2, sans les modifier. La classe `Com` lit dans un thread et écrit depuis deux (le sien renvoie les `NACK`) : le brain n'a qu'une boucle asyncio, sans donnée partagée entre threads ([architecture 5.2](../ARCHITECTURE%20RP%202027.md#52-processus)), et la case 15.1 demande pyserial-asyncio-fast. `Com` reste pour les scripts de banc.

**Un seul écrivain, sans file.** Chaque envoi est un `StreamWriter.write` synchrone, fait depuis la boucle. Il n'y a donc qu'un écrivain, et aucun `await` entre une vérification et son envoi : `stop(URGENT)` est enregistré avant tout `await`, et un renvoi de `set_max_speed` ne suit jamais un `stop()` (ADR 0010). La case 12.3 « Un seul écrivain côté Python (file asyncio) », qui vise `com.py`, reste ouverte.

**Port.** `TeensyMotion(clock, serial_number=…)` cherche le port parmi ceux de `serial.tools.list_ports.comports()` à chaque tentative d'ouverture : il le retrouve même si son nom change au rebranchement. `TeensyMotion(clock, path=…)` ouvre un chemin donné, celui de la Teensy virtuelle ([ADR 0016](0016-virtual-teensy.md)). Le numéro de série est dans `config/robot.json` (`teensy.motor_serial_number`). Il n'est pas encore connu : il vaut `null` et figure dans `provisional`, donc il sera refusé en profil `match` (9.1). L'adaptateur n'a pas besoin du lien `/dev/dvb-motor` de la règle udev (case 20). La recherche lit le système (`comports()`) : elle tourne dans un thread (`asyncio.to_thread`), hors de la boucle du `SafetyMonitor` (architecture 5.2).

**Lecture et lien perdu.**

- `run()` ouvre le port, lit, découpe les trames (`FrameDecoder`) et les aiguille dans la même tâche : une exception remonte au `TaskGroup` (architecture 5.3) au lieu de se perdre dans un rappel de la boucle.
- Lien perdu (`OSError`, fin du flux) : le port est fermé, `link_ok()` devient faux, plus aucun statut n'arrive, et `run()` retente de l'ouvrir toutes les 0,5 s. Le `FAULT` reste l'affaire du `SafetyMonitor` (8.2, [architecture 11.2](../ARCHITECTURE%20RP%202027.md#112-défaillances)).
- Le `GOTO` en cours est alors oublié, comme après un `stop()` : `set_max_speed` rend `False`. Sinon, au rebranchement, un renvoi de l'évitement relancerait un mouvement que le chien de garde a arrêté (« un mouvement arrêté ne repart jamais », ADR 0010). Un `move()` en attente continue d'attendre : l'appelant borne son attente (ADR 0010).
- Annulé, `run()` laisse le port ouvert : le `finally` de `run_brain` envoie encore son `stop(URGENT)` (architecture 5.3). `close()` ferme le port ensuite (9.2).

**Trames, comme usb_com** ([architecture 6.2](../ARCHITECTURE%20RP%202027.md#62-la-bibliothèque-usb_com)).

- Une trame abîmée (COBS, taille ou CRC faux) est comptée, loggée, et reçoit un `NACK`, comme le fait `Com`.
- Une trame entière dont le contenu est faux (ID inconnu, mauvaise taille, valeur hors de son `Enum`) est loggée, sans `NACK` : la renvoyer n'apporterait rien.
- À la réception d'un `NACK`, le dernier message envoyé repart une fois, comme dans `Com`. Un `NACK` n'est jamais retenu comme dernier message.
- **Le dernier `STOP` repart aussi**, tant qu'aucun `MOVE` ne l'a suivi. Le `SafetyMonitor` envoie un heartbeat toutes les 50 ms : s'il en part un entre un `STOP` abîmé et son `NACK`, c'est le heartbeat qui repart, et sans cette règle le robot continuerait de rouler, fin de match comprise (RG H.3, H.4). Envoyé deux fois, un `STOP` ne change rien (ADR 0003), et un vieux `MOVE` ne repart jamais. C'est un ajout au comportement d'usb_com, imposé par les invariants de sûreté.
- Limite qui reste : un `MOVE`, un `RESET_POSE` ou un des 17 `SET_CONTROL_PARAMS` abîmé, suivi d'un heartbeat avant le `NACK`, est perdu. Le `MOVE` perdu se voit au `move_id` du statut, et l'appelant borne son attente ; le `RESET_POSE` n'est jamais confirmé ; la carte ne passe pas `configured`, et l'`INIT` (8.1) renvoie les réglages. Sur l'USB, qui a son propre contrôle d'erreur, une trame abîmée devrait être rare : à vérifier sur la vraie carte (13.6, Points à valider).

**Valeur hors du `float32`.** Un message dont une valeur dépasse le `float32` (au-delà de 3,4e38, une erreur du brain) n'est pas envoyé, et l'erreur est loggée. Comme pour un `MOVE` que la carte ignore, `move()` attend, et l'appelant borne son attente (ADR 0010) ; le port reste utilisable.

**`move_id`.**

- Il va de 1 à 65535, jamais 0 (ADR 0003), et part du `move_id` du premier statut reçu. Ainsi, un brain relancé ne reprend jamais le dernier `move_id` de la carte, dont le statut final terminerait aussitôt le nouveau `move()`.
- `move()` lève `RuntimeError` tant qu'aucun statut n'est arrivé : l'`INIT` attend la carte (8.1). Le contrat du port le dit (`ports/motion.py`) ; `FakeMotion` publie son premier statut dès qu'elle tourne.
- `move()` se termine sur le premier statut final qui porte son `move_id`. Ce statut est vérifié à chaque réception, et non lu dans le `Watch`, qui peut sauter des valeurs.

**Freinage après un `move()` annulé** (ADR 0011). `reset_pose` est refusé jusqu'au premier statut hors `MOVING` qui porte le `move_id` du mouvement annulé. Un statut qui porte un autre `move_id` a pu partir avant que la carte reçoive le `MOVE`. Si la carte a ignoré ce `MOVE` (non réglée, heartbeat perdu, BAU), ce statut ne vient jamais, et `reset_pose` reste refusé jusqu'au mouvement suivant : ces cas mènent en `FAULT` ou passent par l'`INIT`.

**`reset_pose`.** Il est confirmé par un statut dont la pose est à 1e-6 près (m et rad) de celle envoyée, θ comparé modulo 2π. Le `float32` du fil donne environ 2,4e-7 sur la table, et la carte ramène θ dans [−π, π). Cela suppose un robot immobile : sur la Teensy virtuelle, la carte dit `STOPPED` dès que sa consigne s'arrête, mais l'asservissement ramène encore le robot d'environ 1 mm sur elle, jusqu'à 1,8 s après un mouvement annulé à 0,4 m/s. Un `RESET_POSE` envoyé pendant ce temps n'est jamais confirmé, parce que la pose a bougé d'un pas de codeur avant le premier statut. Le recalage (8.1) attendra donc une pose immobile, ou l'on confirmera à `POSITION_TOLERANCE` près en amendant l'ADR 0010 : à trancher après les mesures sur la vraie carte (Points à valider).

**Deux méthodes ajoutées au `MotionPort`** (amende l'ADR 0010).

- `set_control_params(settings)` envoie les 17 réglages, un `SET_CONTROL_PARAMS` chacun. Elle n'attend pas la carte et ne lève jamais : l'appelant (l'`INIT`, 8.1) attend `configured`. C'est la méthode que prévoyait la case 8.1 ; elle arrive avec 15.1, parce que les tests sur la Teensy virtuelle doivent la régler.
  - `ControlSettings` (`domain/motion.py`) donne à chaque champ le nom de son paramètre dans l'ADR 0003.
  - Les valeurs viendront de `config/robot.json` avec la case 9.1 ; `MAX_ACCEL` y restera `control.max_accel_mps2` (ADR 0015).
  - `FakeMotion` en retient ses quatre limites.
- `current_move()` rend la commande du `move()` en cours, avec la `max_speed` de son dernier envoi, ou `None`. La bande de départ orientée de 6.1 en a besoin (ADR 0015).

**Logs.** Sous `hardware.motion` : ouverture et perte du lien, commandes (sauf les heartbeats), `NACK`, trames abîmées. Sous `hardware.teensy` : les `PRINT`. Le fichier `brain.log` arrive avec 9.3.

**Tests.**

- **Unitaires**, sur un faux flux d'octets avec la `FakeClock`, sur tous les systèmes (`tests/adapters/teensy/test_teensy_motion.py`) : octets de chaque message, drapeaux du statut, `move_id`, trames abîmées, tronquées et collées, `NACK` et renvoi du `STOP`, `PRINT`, `reset_pose` autour de ±π, valeur hors du `float32`, `run()` annulée, lien perdu puis rouvert, port trouvé par son numéro de série.
- **Contrat du `MotionPort`** : la fixture `harness` est paramétrée par `FakeMotion` et par l'adaptateur sur la Teensy virtuelle (ADR 0011). Sur cette dernière, les roues sont les roues fictives de `plant.h`, et les tests sont adaptés en conséquence :
  - ils roulent à 0,4 m/s, la roue droite plafonnant vers 0,495 m/s ;
  - leurs tolérances sont celles d'un asservissement (5 mm, 0,03 m/s), et le freinage compte l'âge du dernier statut.
- Trois comportements d'une vraie boucle de contrôle y apparaissent :
  - après un arrêt urgent, la carte dit `STOPPED` alors que le robot roule encore, moteurs libres (ADR 0010) ;
  - après un arrêt doux, elle dit `STOPPED` quand la consigne s'arrête, puis peut ramener le robot de quelques millimètres sur cette consigne ;
  - à l'arrêt, le maintien en position peut déplacer la pose d'un pas de codeur ; le test de `reset_pose` attend donc une pose immobile.

  Ces assertions vérifient donc l'intention (jamais vers la cible, pose maintenue) et non une égalité.
- **Intégration sur la Teensy virtuelle** (`test_teensy_motion_virtual.py`) : débranchement puis rebranchement, chien de garde quand le heartbeat s'arrête, renvoi après un `NACK` de la carte.

## Alternatives écartées

- **`Com` dans un thread qui pousse dans une file asyncio** (architecture 5.2, pilote bloquant) : `Com` écrit depuis deux threads et partage son dernier message entre eux, et la case 15.1 demande pyserial-asyncio-fast.
- **Réécrire `Com` en asyncio** : usb_com n'est pas l'objet de cette case, et ses scripts de banc s'en servent.
- **Une file d'envoi asyncio** : elle place un `await` entre la vérification et l'envoi, ce que l'ADR 0010 interdit pour `stop(URGENT)` et `set_max_speed`.
- **Un chemin de port seul** (`/dev/dvb-motor` de la règle udev) : il faudrait la case 20 pour le moindre essai, alors que l'architecture reconnaît la Teensy par son numéro de série (6.1, 6.2).
- **Réglages envoyés par l'adaptateur à chaque connexion** : la case 8.1 prévoit une méthode du port, appelée par l'`INIT`, qui attend ensuite `configured`.
- **Renvoyer au `NACK` le dernier message qui n'est pas un heartbeat** : un vieux `MOVE` pourrait repartir après un `BLOCKED`. On garde le comportement d'usb_com (architecture 6.2), plus le renvoi du dernier `STOP`.
- **Renvoyer au `NACK` le dernier message seulement, comme `Com`** : un `STOP` abîmé suivi d'un heartbeat serait perdu.
- **Confirmer `reset_pose` à `POSITION_TOLERANCE` près** : l'ADR 0010 et la case 15.1 demandent la précision du fil. À revoir si, sur la vraie carte, le maintien en position bouge la pose avant le premier statut (Points à valider).

## Conséquences

- `build_ports` (9.2) branche `TeensyMotion` en profil `match` et `test` avec le numéro de série de la config, lance `run()` dans le `TaskGroup`, et appelle `close()` après le `finally` de `run_brain`.
- L'`INIT` (8.1) appelle `set_control_params`, puis attend `configured`, et renvoie les réglages s'il ne vient pas. Les 17 valeurs vont dans `config/robot.json` avec la case 9.1.
- La bande de départ orientée (6.1) lit `current_move()`.
- La case 15.2 extraira de cet adaptateur la partie « lien » (ouverture, lecture, `NACK`) quand la carte actionneurs en aura besoin.
- **Points à valider** : le numéro de série de la Teensy moteur ; les trames abîmées sur le vrai USB ; la pose maintenue après `RESET_POSE` sur la vraie carte.
