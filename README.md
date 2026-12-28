# Dumroo Clinical Platform

Plateforme de démonstration clinique combinant un pipeline déterministe DuckDB, la pseudonymisation des données, des requêtes LangGraph validées, une API FastAPI, une synchronisation Supabase et un dashboard Next.js.

## Fonctionnalités

- Ingestion des quatre fichiers CSV avec quarantaine des lignes invalides.
- Normalisation des dates, des médicaments et des unités HbA1c.
- Pseudonymisation des identifiants et création de tables analytiques anonymisées.
- Calcul exact de la question de recherche et rapport d'audit agrégé.
- API FastAPI pour les comptages, les requêtes en langage naturel et les trajectoires.
- Dashboard Next.js pour consulter la cohorte, l'audit et explorer les trajectoires.
- Privacy gate : les cohortes de moins de 10 patients sont supprimées avec une réponse HTTP 403.

## Architecture

```text
CSV sources
  -> pipeline DuckDB (ingestion, normalisation, pseudonymisation)
  -> API FastAPI
  -> dashboard Next.js

API FastAPI
  -> DuckDB en local
  -> Supabase/PostgreSQL en production
```

Le synchroniseur Supabase transfère uniquement les tables anonymisées et les métriques d'audit agrégées. Les lignes brutes de quarantaine restent locales.

## Prérequis

- Python 3.12 ou supérieur et [uv](https://docs.astral.sh/uv/).
- Node.js 20.9 ou supérieur et npm.
- Git.
- Un projet Supabase uniquement pour la synchronisation et la production.

## Démarrage local

Les commandes ci-dessous sont à exécuter depuis la racine du dépôt, sauf indication contraire.

### 1. Installer le backend et exécuter le pipeline

```bash
uv sync
cp .env.example .env
```

Renseigner `.env` avec les valeurs locales nécessaires. Le backend local utilise DuckDB par défaut. `GOOGLE_API_KEY` n'est nécessaire que pour l'endpoint `/query/ask` ; les variables Supabase ne sont nécessaires que pour la synchronisation ou la production.

Exécuter ensuite le pipeline sur le dataset local :

```bash
uv run python -m src.cli --data-dir ./coherent-clinical-data-csv/coherent-clinical-data-csv
```

Remplacer `--data-dir` par le dossier contenant les quatre CSV si nécessaire. Par défaut, le pipeline crée `clinical_data.duckdb` et `audit_report.json`, deux fichiers ignorés par Git.

### 2. Démarrer l'API

```bash
uv run uvicorn src.api.main:app --reload --port 8010
```

L'API est disponible sur `http://localhost:8010`, avec la documentation interactive sur `http://localhost:8010/docs`.

### 3. Démarrer le dashboard

Dans un second terminal :

```bash
cd frontend
npm ci
cp .env.example .env.local
npm run dev
```

Le dashboard est disponible sur `http://localhost:3010`. La variable `NEXT_PUBLIC_API_URL` doit pointer vers l'API locale, par exemple `http://localhost:8010`. Pour une API déployée sur Vercel, inclure le préfixe `/api` dans cette URL.

## Configuration

| Variable | Utilisation |
| --- | --- |
| `DATA_BACKEND` | `duckdb` en local (défaut), `supabase` pour l'API de production. |
| `DUCKDB_PATH` | Chemin de la base DuckDB locale. |
| `DATABASE_URL` | Connexion PostgreSQL utilisée par l'API Supabase et le synchroniseur. |
| `FRONTEND_URL` | Origine autorisée par CORS, par exemple `http://localhost:3010`. Plusieurs origines peuvent être séparées par des virgules. |
| `GOOGLE_API_KEY` | Clé nécessaire uniquement aux requêtes en langage naturel via `/query/ask`. |
| `HMAC_SECRET_SALT` | Secret utilisé pour la pseudonymisation ; fournir une valeur sécurisée hors développement local. |
| `NEXT_PUBLIC_API_URL` | URL publique de l'API configurée dans `frontend/.env.local`. |

Ne jamais committer `.env`, les CSV sources, les bases DuckDB ou les secrets Supabase.

## Tests et vérification

```bash
uv run pytest
npm --prefix frontend run build
```

Avec l'API locale démarrée, vérifier également les endpoints :

```bash
curl http://localhost:8010/health
curl http://localhost:8010/research-question
curl http://localhost:8010/audit/report
```

## Synchronisation Supabase

Avec `DATABASE_URL` configuré, valider d'abord le schéma et les volumes en lecture seule :

```bash
uv run python -m src.pipeline.sync_supabase --dry-run
```

Puis effectuer la synchronisation réelle :

```bash
uv run python -m src.pipeline.sync_supabase
```

La seconde commande modifie les tables cibles dans Supabase. Le synchroniseur peut créer le schéma cible si nécessaire ; vérifier les droits d'écriture. La synchronisation ne transfère ni les CSV bruts ni les lignes brutes de quarantaine.

## Déploiement Vercel

Utiliser deux projets Vercel depuis ce dépôt :

1. **Backend** : root directory `.`, Python 3.12 et point d'entrée `main:app`. Configurer `DATA_BACKEND=supabase`, `DATABASE_URL`, `HMAC_SECRET_SALT`, `FRONTEND_URL` avec l'URL du dashboard, et `GOOGLE_API_KEY` si `/query/ask` est utilisé.
2. **Frontend** : root directory `frontend`, avec `NEXT_PUBLIC_API_URL=https://<backend>.vercel.app/api`.

La production doit utiliser Supabase : les fichiers DuckDB locaux et l'ingestion CSV ne constituent pas un stockage de production persistant. Le synchroniseur doit disposer des droits de création et d'écriture sur les tables anonymisées, les tables d'audit et le résumé de quarantaine.

## Arborescence

- `src/pipeline/` : ingestion, normalisation, pseudonymisation, métriques et synchronisation Supabase.
- `src/analytics/` : statistiques agrégées des trajectoires.
- `src/agent/` : schémas Pydantic, graphe LangGraph et auto-réparation.
- `src/api/` : application FastAPI et endpoints.
- `src/db.py` : sélection de la connexion DuckDB ou Supabase.
- `frontend/` : dashboard Next.js App Router.
- `tests/` : tests du pipeline, de l'API, des requêtes et de Supabase.
- `main.py` : point d'entrée FastAPI déployé sous `/api` sur Vercel.

## Diagnostic rapide

- **Erreur CORS ou `API unavailable`** : vérifier que l'API écoute sur le port 8010, que `NEXT_PUBLIC_API_URL` est correct et que `FRONTEND_URL` contient l'origine exacte du dashboard (`http://localhost:3010` ou `http://127.0.0.1:3010`).
- **Une section reste en chargement** : inspecter les réponses de `/research-question` et `/audit/report` dans l'onglet Network. Le dashboard les charge indépendamment ; une requête lente ne bloque plus l'autre section.
- **`GOOGLE_API_KEY is required`** : configurer la clé uniquement si l'endpoint `/query/ask` est appelé.
- **HTTP 403 sur un comptage** : vérifier le privacy gate ; une cohorte de moins de 10 patients est volontairement supprimée.
