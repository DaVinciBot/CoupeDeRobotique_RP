# Modèle d'édition

Point de départ d'un nouveau thème : ce dossier contient tous les fichiers d'un module d'édition, vides. L'objectif est une table jouable en simulation quelques jours après la sortie du règlement ([architecture, section 0](../../docs/ARCHITECTURE%20RP%202027.md#0-un-code-réutilisable-dune-année-sur-lautre)).

Tout ce qui dépend du thème de l'année va dans le module d'édition, et seulement là. Le socle ne l'importe jamais : c'est la config qui choisit l'édition (`"edition": "cdr_2027"`).

## Contenu

| Fichier | Rôle | Défini par |
| --- | --- | --- |
| `__init__.py` | Point d'entrée : `load()` lit les fichiers et renvoie l'objet `Edition` du module ([ADR 0006](../../docs/adr/0006-edition-interface.md)) | TODO 2.7 |
| `arena.json` | Table : dimensions, bordures, zones, éléments de jeu, symétries, tags ArUco | TODO 2.2, 2.4 |
| `calibration.json` | Recalage avant le match : bordures à toucher, dans l'ordre, et point d'où pousser contre chacune ([ADR 0020](../../docs/adr/0020-match-and-safety.md)) | TODO 8.1 |
| `scoring.json` | Barème : points de chaque action, et phases du match propres à l'édition. Aucun point dans le code | TODO 2.5 |
| `actions.py` | Actions de jeu, enregistrées par nom dans le registre du socle | TODO 7.1 |
| `rules.py` | Garde-fous des règles de jeu : actions autorisées, zones interdites, zones d'arrivée | TODO 2.7, 7.2 |
| `sim.py` | Comportement des éléments de jeu en simulation, score estimé | TODO 2.7, 11.1 |
| `strategies/homologation.strategy.json` | Stratégie d'homologation : sortir de la zone de départ, une action, revenir (RG I.3.b) | TODO 2.6 |

## État du modèle

Le modèle se remplit en même temps que le socle (sections 2 et 7 de [docs/TODO.md](../../docs/TODO.md)). Tant que les types du socle n'existent pas :

- `__init__.py` charge l'édition, et `rules.py` ne donne que les zones d'arrivée ; `actions.py` et `sim.py` ne contiennent qu'une docstring ;
- `arena.json` suit le schéma de la case 2.2 ([ADR 0002](../../docs/adr/0002-arena-format.md)). Il ne décrit que la table habituelle (3000 × 2000 mm, bordures de 22 mm sur 70 mm, tags ArUco 1–5 et 6–10 de RG G.6), sans zone ni élément ;
- `scoring.json` suit le schéma de la case 2.5 ([ADR 0005](../../docs/adr/0005-scoring-and-strategy-format.md)), sans barème ni phase ;
- `calibration.json` suit le schéma de la case 8.1 ([ADR 0020](../../docs/adr/0020-match-and-safety.md)), sans contact : le robot garderait la pose où il a été posé ;
- `homologation.strategy.json` suit déjà le format `cdr.strategy` ([architecture, section 9.1](../../docs/ARCHITECTURE%20RP%202027.md#91-format)), sans étape.

La PR qui ajoute un type ou un schéma au socle met à jour le fichier correspondant ici, pour que le modèle reste chargeable.

## Démarrer une édition

1. Copier le dossier : `cp -r editions/_template editions/cdr_<année>`.
2. Remplacer `_template` par l'identifiant de l'édition dans `arena_id` de la stratégie. L'`id` de l'édition est le nom du dossier.
3. Remplir `arena.json` (en mm et en degrés) avec le plan de l'annexe du règlement, côté bleu puis symétriques. Vérifier les dimensions de la table. Faire relire les coordonnées par une deuxième personne.
4. Remplir `scoring.json` avec le barème et les phases du match, en citant l'article du règlement pour chaque entrée.
5. Écrire les actions, puis les garde-fous dans `rules.py`, en citant l'article du règlement pour chacun.
6. Décrire les éléments de jeu en simulation dans `sim.py`.
7. Écrire la stratégie d'homologation.
8. Écrire le recalage dans `calibration.json` : deux bordures perpendiculaires, accessibles depuis la zone de départ.
9. Ajouter les mots du nouveau thème à `THEME_WORDS` dans `tools/core_check/theme_words.py`, pour que la CI les refuse dans le socle.
10. Choisir l'édition dans `config/robot.json`.

Les tests de `editions/tests/` vérifient toute édition sans rien écrire : chargement par son nom et symétrie de la table, zones et éléments sur la table, zones d'arrivée hors des aires adverses (RG H.4), forme de la stratégie d'homologation (RG I.3.b). Les tests propres au thème (cotes du plan, barème) vont dans `editions/cdr_<année>/tests/`.

Les anciens modules d'édition restent dans le dépôt, pour pouvoir rejouer leurs logs et leurs stratégies.
