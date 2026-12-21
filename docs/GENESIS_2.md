# GENESIS 2 — programme de recherche

## Phase 0 : faisabilité (protocole avant collecte)

Source : [API Équidés](https://www.data.gouv.fr/dataservices/api-equides), service indépendant de l'IFCE, métadonnées et date d'extraction obligatoirement conservées. Documentation : https://docs.api-equides.org/.

- Échantillon de 120 clés cheval distinctes maximum, 40 par mois janvier, juillet et octobre 2026, archives vérifiées par empreinte, exclusions historiques respectées, tirage déterministe sans considérer les arrivées.
- Rapprochement conservateur : nom, année de naissance déduite de l'âge, père ET mère, correspondance unique ; aucune imputation, aucun rapprochement approximatif automatique. Les ambiguïtés et absences restent dans le dénominateur.
- Audit d'ascendance cinq générations ; couverture distincte de la répétition des ancêtres. Ce dernier comptage n'est pas un coefficient de consanguinité.
- Inventaire de l'existence des indices ITR/BTR et des millésimes, sans utiliser leurs valeurs dans des caractéristiques historiques. Un millésime ne prouve pas une date de publication.
- 242 appels maximum, délai de 1 seconde, accès public sans abonnement ni authentification, arrêt en cas d'erreur, traces horodatées et provenance. Ne jamais collecter massivement par pagination profonde ; vérifier un éventuel fichier source publié avant mise à l'échelle.
- Résultats en artefact GitHub Actions, aucun changement des modèles, aucune mise en production ni prédiction.

## Phase 1 : étude de faisabilité élargie (après revue)

Vérifier manuellement un sous-échantillon de liens, mesurer les biais de couverture par âge, race et période. Vérifier les dates et versions des indices et du registre ; conserver le cache par identité IFCE et extraction. Pour les chevaux nés avant une épreuve, l'ascendance biologique est antérieure, mais sa disponibilité ou correction dans le registre à cette date n'est pas garantie. Aucune valeur dynamique issue d'un cliché ultérieur n'est autorisée en simulation historique.

## Phase 2 : analyse descriptive, puis validation temporelle

Comparer les associations historiques de GENESIS original (père/mère) avec les identités IFCE et les niveaux de parenté, en utilisant les observations sportives antérieures à la date d'analyse, à l'exclusion du cheval étudié et des données du jour. Étudier l'ascendance étendue et, si justifié, les coefficients de consanguinité calculés correctement sur pedigree incomplet, en documentant l'incertitude. Les indices génétiques et de performance ne peuvent être étudiés en historique que lorsque leur publication antérieure est prouvée, sinon en observation prospective. Contrôler la confusion par âge, sélection et environnement. Toute comparaison de performances de modèles doit faire l'objet d'un protocole indépendant et d'une revue avant modification des modèles actifs. Aucun changement de Fusion, Full50, V3 ou V4 dans ce chantier initial.
