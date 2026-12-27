# Attaques par recoupement (*differencing attacks*)

## Principe

Une attaque par différenciation exploite plusieurs requêtes agrégées pour isoler une personne, même si chaque réponse individuelle semble assez large. L'attaquant peut combiner les réponses de l'API avec des informations externes (âge, diagnostic, traitement, date) pour retrouver un individu.

Soient `Q1` et `Q2` les ensembles de patients correspondant à deux requêtes. Si deux cohortes imbriquées comptent 120 et 119 patients, leur différence contient un patient :

```text
Q1 - Q2 = { p ∈ Q1 | p ∉ Q2 }
|Q1 - Q2| = 1
```

Dans l'exemple de la spécification, soustraire le compte d'une cohorte privée d'une cible à celui de la cohorte complète peut révéler `Count(C) - Count(C ∧ ¬Cible) = 1`. Le seuil appliqué à chaque requête ne suffit donc pas : deux comptes supérieurs ou égaux à 10 peuvent révéler une différence inférieure à 10.

## Seuil strict actuel

La *privacy gate* de l'API bloque tout compte strictement inférieur à 10 :

```text
count < 10  →  HTTP 403
"Suppressed: cohort size < 10"
```

Cela inclut bien **`0`**, ainsi que 1 à 9 : zéro n'est pas une exception autorisée. Les points de terminaison de comptage ne renvoient pas la valeur exacte dans ce cas. Cette règle réduit la divulgation directe d'une petite cohorte, mais elle ne détecte pas les recoupements entre requêtes et ne garantit pas la confidentialité différentielle. Le statut 403 peut encore indiquer qu'un compte est sous le seuil.

## Détection des différences d'ensembles

Pour deux requêtes d'une même session, la contre-mesure recommandée est de calculer, dans un composant backend de confiance :

```text
|Q1 - Q2| < 10    → bloquer ou masquer la réponse
|Q2 - Q1| < 10    → bloquer ou masquer la réponse
|Q1 △ Q2| < 10    → alerte sur la différence symétrique
```

Ici `-` désigne la différence ensembliste, pas la soustraction des nombres de patients. La différence symétrique `Q1 △ Q2` couvre les deux sens. Les comptes seuls ne suffisent pas à calculer ces cardinalités : il faut aussi la sémantique canonique des requêtes et, idéalement, les ensembles pseudonymisés restés dans DuckDB. Une implémentation future doit conserver un historique de session, normaliser les spécifications Pydantic et contrôler ces différences avant toute divulgation. Ce détecteur de session n'est **pas implémenté** dans la version actuelle.

## Confidentialité différentielle et bruit de Laplace

La confidentialité différentielle (DP) fournit une garantie mathématique distincte du k-anonymat. Pour une fonction `f` de sensibilité `Δf`, le mécanisme de Laplace est :

```text
M(D) = f(D) + Lap(Δf / ε)
```

`Lap(b)` a pour densité `1 / (2b) × exp(-|x| / b)`. Pour un comptage avec ajout/suppression d'un patient, `Δf = 1` ; `ε` est le budget de confidentialité consommé. Les requêtes suivantes consomment également du budget et doivent être composées selon un modèle DP documenté.

Le bruit peut produire des comptes négatifs ou non entiers ; tout arrondi ou bornage doit faire partie d'une conception DP validée. Ajouter du bruit au hasard à l'API actuelle ne suffirait pas à revendiquer la DP. **Le mécanisme de Laplace et la gestion du budget ε ne sont pas implémentés** : les comptes exposés sont actuellement exacts lorsqu'ils atteignent 10 ou plus.

## État et priorités

- Implémenté : blocage HTTP 403 de chaque compte `< 10`, y compris `0`, et absence de projection de lignes individuelles.
- Documenté mais non bloqué en session : détection `|Q1 - Q2| < 10`, requêtes complémentaires et historique de session de l’attaquant.
- À ajouter pour une protection plus forte : contrôle des différences d'ensembles dans le backend, limitation des requêtes liées, puis éventuellement DP avec Laplace et comptabilité du budget ε.
