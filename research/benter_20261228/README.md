# Turf Lab • Expérience Benter du 28 décembre 2026

**Décision : conserver les modèles actuels, confirmer les 9 variables sur de nouvelles courses.** Étude rétrospective, sans pari et sans modification de la cohorte des 200 courses. Les résultats du trimestre avaient déjà été consultés. Aucun gain de rentabilité ne peut en être déduit.

## Gagnant • 1 113 courses sans recul, juillet à septembre 2026

La perte logarithmique mesure la qualité des probabilités. Plus elle est faible, mieux c’est. Les succès comptent les courses où le premier choix du modèle gagne.

| Modèle | Perte | Succès |
|---|---:|---:|
| V3 figé | 2,13030 | 288 |
| V4 figé | 2,12156 | 284 |
| Full50 figé | 2,07868 | 306 |
| Logit 50 | 2,07228 | 304 |
| Logit 59 | 2,06336 | 297 |
| LightGBM 50 | 2,07771 | 287 |
| LightGBM 59 | 2,07321 | 292 |
| CatBoost 50 | 2,07103 | 293 |
| CatBoost 59 | 2,06526 | 292 |

Effet isolé des neuf variables sur le logit : −0,00892 [−0,01573 ; −0,00187]. Les écarts pour les deux méthodes à arbres restent incertains. Rééchantillonnage apparié de 2 000 séries de journées, intervalles à 95 % exploratoires sans correction pour comparaisons multiples. Les comparaisons à la version déployée incluent aussi des différences de période et de traitement.

## Classements • 1 093 arrivées exploitables

Analyse complémentaire postérieure au diagnostic gagnant, avec 12 356 courses pour l’apprentissage et 1 017 pour le réglage. Même règle de sélection séquentielle pour tous, probabilité de l’ensemble calculée par somme sur les ordres. Les 20 autres courses sont exclues faute de cinq rangs valides et uniques selon le filtre historique.

| Modèle à cinq positions | Perte Top 5 sans ordre | 4 sans ordre | 5 sans ordre | 4 ordre | 5 ordre |
|---|---:|---:|---:|---:|---:|
| Full50 figé | 6,00254 | 33 | 29 | 2 | 0 |
| Témoin 50 réentraîné | 6,00232 | 33 | 31 | 2 | 0 |
| Variante 59 | 5,96700 | 35 | 30 | 4 | 2 |

Écart de perte à entraînement comparable : −0,03532 [−0,04758 ; −0,02260]. Pas d’amélioration démontrée du nombre de sélections exactes. Deux réussites en ordre sont insuffisantes pour conclure.

Harville simple donne 6,48337. Avec les exposants locaux 1 / 0,761 / 0,560 / 0,368 / 0,291 on obtient 6,07008, et 6,06817 avec deux régimes de dispersion. Cette approximation de HERD utilise 1 moins l’entropie normalisée de Full50 coupée à la médiane de calibration. Elle ne prétend pas reproduire une définition HERD propriétaire. Les exposants seuls ne modifient pas le classement glouton. Full50 à cinq positions reste supérieur à ces trois variantes sur la perte.

## Marché • Diagnostic distinct

741 grilles de référence en calibration et 854 en test, complètes et horodatées entre 24 heures et plus de 5 minutes avant le départ programmé. Probabilités inverses normalisées. La date de rapport ne prouve pas la disponibilité effective de la capture historique à cet instant. Aucun prix final ou postérieur n’est injecté dans les modèles sportifs.

| Source | Perte | Succès sur 854 |
|---|---:|---:|
| Marché recalibré | 1,93849 | 274 |
| Marché + Full50 | 1,92178 | 277 |
| Marché + logit 59 | 1,91634 | 283 |

Gain de perte du dernier modèle sur le marché recalibré : 0,02215 [0,00850 ; 0,03602]. La combinaison utilise un softmax des log-probabilités pondérées. Lorsque Full50 est plus optimiste que la référence, il prévoit 10,50 % en moyenne sur 5 120 partants, contre 7,32 % observés et 7,22 % après combinaison. Dans l’autre groupe, 6,29 % prévus contre 9,52 % observés et 9,63 % après combinaison.

**Évolution des cotes non évaluée.** Deux grilles ordonnées complètes en calibration et aucune en test. Il faudrait des captures horodatées distinctes avant le départ. Aucun remplacement par les cotes finales.

## Protocole reproductible

Version de départ 567382ba0e87bfe09cdb92037a45f81f400ca523. Reconstruction selon scripts.equal_distance_data avec les sources et contrôles du dépôt. Le périmètre et les trois pertes historiques sont reproduits. 19 137 courses sans recul sur 28 591 épreuves, hors novembre 2024 incomplet. Les déclarations sont rétrospectives.

- 2022, 3 375 courses pour le logit initial. Pour chaque sortie suivante on compare la fraction d’adversaires devancés à celle attendue sous un modèle par paires. Les non-classés sont regroupés en queue. Seules les sorties sans recul des jours précédents depuis 2023 alimentent les neuf variables. Les 50 variables de départ gardent leur historique d’origine.
- Les deux premières variables décrivent le résidu global et les quatre dernières sorties. Les sept suivantes mesurent l’écart au résidu global par distance à 150 m près, piste, départ, driver, ferrure déclarée, corde et catégorie. Régularisation vers zéro. Le driver est mesuré pour le couple cheval-driver. L’opposition est prise en compte dans le score attendu.
- 2023–2025, 12 514 courses d’apprentissage. Premier trimestre 2026 pour les températures. Deuxième trimestre pour les exposants et les combinaisons avec le marché. Troisième trimestre pour l’évaluation. Classifieurs binaires à arbres ramenés à des probabilités par course et logit conditionnel. Les trois méthodes utilisent les mêmes entrées standardisées et indicateurs de données manquantes.
- Python 3.12.16, NumPy 2.3.5, SciPy 1.17.0, CatBoost 1.2.10, LightGBM 4.7.0, scikit-learn 1.8.0, pandas 2.2.3, openpyxl 3.1.5.

Exécuter depuis la racine d’une copie propre de cette branche. Les fichiers pickle intermédiaires doivent être produits localement par cette séquence.

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=3 PYTHONPATH="$PWD"
python -m scripts.equal_distance_data
for stage in prepare fit evaluate ranks; do
  python "research/benter_20261228/${stage}_benter.py" || exit 1
done
```

Les résultats agrégés sont dans [results.json](results.json) et [rank_results.json](rank_results.json). Le script produit aussi test.csv pour vérifier chaque course. Aucun déclencheur quotidien ajouté.
