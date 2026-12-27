# Design et journal IA

## Architecture hybride

Le cœur est local et déterministe : les quatre CSV sont ingérés dans DuckDB, puis normalisés (dates, metformine, HbA1c, doublons, clés orphelines) avec quarantaine et audit. La pseudonymisation HMAC-SHA256 et l'option de décalage des dates précèdent les tables analytiques ; le calcul de cohorte reste en SQL exact.

La couche IA ne reçoit pas les lignes patients. Pydantic valide `ClinicalQuerySpec`, LangGraph orchestre Gemini avec `auto_repair` limité à trois essais, puis l'exécution en SQL paramétré et une privacy gate (`count < 10`, donc `0` inclus) protègent les comptages. La synchro Supabase est en allow-list : tables anonymisées, audit et résumé agrégé de quarantaine, jamais le `quarantine_log` brut. Next.js consomme seulement l'API via `NEXT_PUBLIC_API_URL`.

## Limites et choix

- Pas de RAG sur les données patients : le volume, l'exactitude et la confidentialité favorisent une traduction bornée du langage naturel vers un comptage validé.
- Les *differencing attacks* sont documentés, mais la détection de différences entre requêtes d'une session et le bruit de Laplace ne sont pas bloqués/implémentés ; le seuil par réponse reste la protection active.
- DuckDB local et les CSV ne conviennent pas au système de fichiers éphémère de Vercel. Une base persistante comme Supabase/PostgreSQL est nécessaire pour la production.
- Le sel HMAC de développement est un repli local ; une valeur secrète doit être fournie hors dépôt en production.

## AI Log honnête

L'IA a généré les modules du pipeline, les schémas et le graphe LangGraph, les points de terminaison FastAPI, les tests, la synchro Supabase et le dashboard Next.js. Le cadrage imposait SQL déterministe, zéro PII au LLM, réparation bornée et seuil strict.

Problèmes et ajustements : le dossier CSV était doublement imbriqué (`coherent-clinical-data-csv/coherent-clinical-data-csv`), ce qui a imposé le bon `--data-dir` ; la pré-version Supabase a produit `schema_valid=false` avant la création des tables cibles, sans écriture ; le dry-run a confirmé `writes_performed=0`.

Contrôles et corrections effectués manuellement dans la session : revue du code et des chemins, exécution du pipeline et vérification du résultat officiel de 66 patients, tests (`11 passed`), build Next.js, test navigateur du message 403, dry-run et scan des secrets. Le sync réel Supabase, le déploiement Vercel, la démo vidéo et la soumission ne sont pas réalisés.
