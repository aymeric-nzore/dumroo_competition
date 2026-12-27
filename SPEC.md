# **Dumroo Hackathon 3 — Spécification Technique & Architecture (Mini Clinical Data Platform)**

Document de cadrage technique pour l'ingestion, le nettoyage, la pseudonymisation et l'interrogation sécurisée de données de santé synthétiques.

# **1\. Objectif & Question de Recherche Exacte**

Le projet consiste à bâtir une plateforme de données cliniques reproductible, paramétrable via `--data-dir`, sans aucun identifiant ni résultat codé en dur (*hardcoded*). Le système traite 4 tables CSV représentant environ 340 Mo et 1,9 million d'enregistrements pour fournir une base analytique conforme, auditable et interrogeable via API REST.

## **Cohorte Cible & Critères d'Inclusion**

La plateforme doit répondre de façon strictement déterministe à la question de recherche suivante :

*« Combien de patients âgés de 18 ans ou plus lorsqu'ils ont commencé la metformine, atteints de diabète de type 2, ont eu au moins un test HbA1c supérieur à 5,7 % après leur première date de prise de metformine ? »*

| Critère d'évaluation | Règle d'implémentation métier | Source de vérité / Nomenclature |
| :---- | :---- | :---- |
| **Pathologie** | Diagnostic présent à n'importe quelle date (`conditions.csv`) | Code SNOMED `44054006` (`"Diabetes"`) |
| **Index Traitement** | Date `START` la plus ancienne pour une prescription de metformine | `medications.csv` (normalisé générique) |
| **Âge à l'Index** | Âge calculé à la date de première prise : `DATEDIFF('year', birthdate, first_metformin_date) >= 18` en ajustant au jour calendaire exact | `patients.csv` (`BIRTHDATE`) vs `START` |
| **Biologie (HbA1c)** | Valeur strictement supérieure à `5.7` avec unité standardisée `%` | Code LOINC `4548-4` (`observations.csv`) |
| **Temporalité du Test** | Date du test strictement postérieure au jour calendaire d'initiation : `observation_date > first_metformin_date` | `observations.csv` (`DATE`) |

# **2\. Décision d'Architecture Critique : Déterministe vs IA (Gemini \+ LangGraph)**

L'architecture sépare rigoureusement la manipulation des données brutes (confiée à un moteur relationnel OLAP local) et la couche de découverte en langage naturel (confiée au LLM via un graphe sécurisé).

## **Matrice d'Arbitrage Technique**

| Facteur de Décision | CSV Bruts vers LLM (Rejeté) | Moteur Déterministe DuckDB (Validé) |
| :---- | :---- | :---- |
| **Volume de données** | 1,9M de lignes / 340 Mo : saturation de contexte, latence élevée, coût prohibitif. | Traitement vectorisé en mémoire, exécution SQL en quelques dizaines de millisecondes. |
| **Exactitude (25 pts)** | Risque avéré d'hallucination sur les jointures temporelles et agrégations complexes. | Exactitude mathématique absolue via moteur relationnel SQL ACID/OLAP. |
| **Confidentialité (25 pts)** | Fuite de données : transmission de noms, adresses et identifiants réels à une API externe. | Zéro PII envoyée à l'extérieur ; isolation locale complète dans DuckDB. |
| **Reproductibilité** | Dépendance à l'inférence non déterministe (température, versions de modèles). | Script CLI entièrement reproductible via commande unique sur tout jeu conforme. |

## **Rôle de la Couche Intelligente (LangGraph \+ Gemini \+ Pydantic)**

* **Cœur Déterministe** : Traitement par pipeline Python avec DuckDB (piloté via l'outil de gestion `uv`). Prise en charge intégrale de l'ingestion, mise en quarantaine, déduplication, normalisation sémantique, pseudonymisation irréversible et exécution des requêtes SQL de cohorte.  
* **Interface Chercheur & Bonus Fonctionnel** : Un agent orchestré avec LangGraph et `langchain-google-genai` utilisant `with_structured_output(..., method="json_schema")`. Le LLM traduit l'intention utilisateur en un objet validé `ClinicalQuerySpec`.  
* **Boucle d'Auto-Réparation (`auto_repair`)** : Si le payload généré viole le schéma Pydantic ou tente d'injecter des attributs non autorisés, l'exception brute est injectée dans une boucle de correction automatique (maximum 3 itérations).  
* **Privacy Gate & K-Anonymat** : Tout résultat SQL renvoyant un volume d'individus strictement inférieur à 10 (`count < 10`) est intercepté et masqué pour prévenir toute tentative de ré-identification.  
* **Déploiement en Ligne (Supabase & Vercel)** : L'architecture maintient une stricte barrière entre l'ingestion locale et l'exposition cloud :  
  * **Local (ETL déterministe DuckDB)** : Traitement exhaustif des 1,9M de lignes en local via CLI. Exécution des règles métiers, quarantaine et pseudonymisation irréversible (HMAC-SHA256).  
  * **En Ligne (Supabase PostgreSQL)** : Synchronisation sélective via `src/pipeline/sync_supabase.py`. Seules les tables nettoyées et pseudonymisées (zéro PII) ou les métriques d'audit/synthèse sont synchronisées par lots (*batch inserts*) pour respecter les quotas et anticiper la mise en veille du free tier.  
  * **Déploiement (Vercel)** : Tableau de bord web léger (Next.js / React) hébergé sur Vercel. Il interroge l'API pour restituer en temps réel : le décompte exact de la cohorte, les synthèses de quarantaine/audit, le statut des tests *bad inputs*, et le module de requête en langage naturel sécurisé.

```
[Requête Utilisateur (NL)]
           │
           ▼
┌───────────────────────┐
│ generate_spec (Gemini)│
└──────────┬────────────┘
           │
           ▼
┌───────────────────────┐         Échec          ┌───────────────────────┐
│     validate_spec     ├───────────────────────►│      auto_repair      │
│  (Pydantic Validation)│◄───────────────────────┤ (Max 3 réinjections)  │
└──────────┬────────────┘        Correction      └───────────────────────┘
           │ Succès
           ▼
┌───────────────────────┐
│      execute_sql      │ (DuckDB Engine)
└──────────┬────────────┘
           │
           ▼
┌───────────────────────┐
│     privacy_gate      ├─► [Résultat bloqué si Count < 10]
└──────────┬────────────┘
           │ Conforme (Count >= 10)
           ▼
[Agrégat Sécurisé & Métadonnées d'Audit]
```

# **3\. Arborescence du Projet Recommandée**

Le projet adopte une structure modulaire stricte garantissant la séparation des responsabilités.

```
dumroo-clinical-platform/
├── pyproject.toml              # Dépendances gérées par uv
├── PROGRESS.md                 # Tracker d'avancement des phases 0 à 6
├── src/
│   ├── cli.py                  # Point d'entrée unique: uv run python -m src.cli --data-dir <path>
│   ├── config.py               # Chemins, sel HMAC, clés Supabase/Google, constantes LOINC/SNOMED
│   ├── pipeline/
│   │   ├── ingest.py           # Chargement CSV -> DuckDB + table quarantine_log
│   │   ├── normalize.py        # Dates ISO-8601, noms génériques, unités uniques, doublons, FK
│   │   ├── privacy.py          # Pseudonymisation déterministe (HMAC-SHA256) + option Date Shifting
│   │   ├── metrics.py          # Calcul exact de la question de recherche & rapport d'audit JSON
│   │   └── sync_supabase.py    # Synchronisation des données pseudonymisées et métriques vers Supabase
│   ├── schemas/
│   │   └── query_spec.py       # Modèles Pydantic (ClinicalQuerySpec, FilterRule, ValidationResult)
│   ├── agent/
│   │   └── query_graph.py      # Graphe LangGraph: parse -> validate -> auto_repair -> execute_safe_sql
│   └── api/
│       └── main.py             # FastAPI (GET /health, POST /query/count, POST /query/ask, GET /audit/report)
├── frontend/                   # Interface web Next.js / React déployée sur Vercel
│   ├── app/                    # Pages de restitution (résultat cohorte, audit, chat NLP)
│   └── package.json
├── tests/
│   ├── test_pipeline.py        # Tests unitaires sur la logique métier
│   └── test_bad_inputs.py      # "Break your own pipeline" (4+ cas invalides)
└── docs/
    ├── DESIGN_AND_AI_LOG.md    # Document d'1 page + AI Log exigé par le jury
    └── differencing_attacks.md # Note théorique sur les attaques par recoupement
```

# **4\. Spécification du Pipeline de Données (DuckDB)**

## **Ingestion & Table de Quarantaine**

Le chargement ingère les 4 fichiers sources (`patients.csv`, `conditions.csv`, `medications.csv`, `observations.csv`). Les lignes corrompues ne doivent en aucun cas être ignorées silencieusement ; elles sont consignées dans la table `quarantine_log`.

```
CREATE TABLE quarantine_log (
    quarantine_id VARCHAR DEFAULT gen_random_uuid(),
    source_file VARCHAR NOT NULL,
    raw_row_json JSON NOT NULL,
    reason VARCHAR NOT NULL,
    rule_name VARCHAR NOT NULL,
    ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

## **Règles de Normalisation et Métriques d'Audit**

Chaque étape de transformation consigne le volume d'enregistrements modifiés ou écartés dans un rapport d'audit d'ingestion :

* **Standardisation des Dates** : Conversion systématique des dates et timestamps au format strict `DATE` ISO-8601 (`YYYY-MM-DD`). Suppression des artéfacts d'heures ou de fuseaux horaires susceptibles d'altérer la chronologie journalière.  
* **Harmonisation des Médicaments** : Nettoyage textuel (passage en minuscules, suppression des dosages et conditionnements commerciaux) pour mapper les occurrences de dérivés vers le nom générique `metformin` ou le code concept RxNorm associé.  
* **Validation des Unités Biologiques** : Pour le code LOINC `4548-4` (HbA1c), vérification que l'unité est déclarée en `%`. Si l'unité est en `mmol/mol`, conversion arithmétique via la formule standard IFCC vers DCCT :  
  \$\$% \= (0.09148 \\times \\text{mmol/mol}) \+ 2.152\$\$  
  Toute unité inconnue ou incompatible entraîne la redirection de l'enregistrement vers `quarantine_log`.  
* **Dédoublonnage Strict** : Dédoublonnage exact par empreinte de ligne complète. Journalisation du delta d'enregistrements purgés.  
* **Intégrité Référentielle** : Validation de la présence de la clé étrangère `PATIENT` dans `patients.csv`. Tout événement clinique rattaché à un identifiant inconnu est mis en quarantaine pour anomalie d'intégrité orpheline.  
* **Contrôles de Complétude** : Rejet systématique des lignes dépourvues d'identifiant patient, sans date d'événement, ou dont la mesure quantitative d'HbA1c n'est pas un flottant valide.

## **Pseudonymisation & Option Date Shifting**

* **Suppression des Identifiants Directs** : Les colonnes nominatives (`FIRST`, `LAST`, `MAIDEN`, `ADDRESS`, `SSN`, `DRIVERS`, `PASSPORT`) sont systématiquement exclues des tables analytiques finales.  
* **Pseudonymisation Déterministe** : Génération d'un identifiant pseudonyme `anon_id` via hachage cryptographique keyed-hash :  
  \$\$\\text{anon\_id} \= \\text{HMAC-SHA256}(\\text{SECRET\_SALT}, \\text{original\_id})\$\$  
  Ce traitement garantit la cohérence des jointures relationnelles sans exposer l'identifiant original.  
* **Option Date Shifting (`--shift-dates`)** : Implémentation d'un module de translation temporelle. Un décalage d'entiers pseudo-aléatoire mais déterministe \$\\Delta \\in \[-365, \+365\]\$ jours est calculé par patient :  
  \$\$\\Delta\_{\\text{patient}} \= (\\text{Hash}(\\text{anon\_id}) \\pmod{731}) \- 365\$\$  
  Ce décalage est appliqué uniformément sur l'ensemble des dates associées à ce patient (`BIRTHDATE`, `START`, `DATE`). La cohérence relative (intervalles d'âge, antériorité relative des tests par rapport aux prescriptions) est mathématiquement préservée à l'identique.

# **5\. Modèles Pydantic & Graphe LangGraph (`auto_repair`)**

## **Modèles Pydantic de Spécification de Requête (`src/schemas/query_spec.py`)**

```py
from typing import Literal, Optional
from pydantic import BaseModel, Field

class DiagnosisFilter(BaseModel):
    snomed_code: str = Field(description="Code SNOMED-CT exact pour la condition, ex: 44054006")
    description: Optional[str] = Field(default=None, description="Description clinique de la pathologie")

class MedicationFilter(BaseModel):
    generic_name: str = Field(description="Nom générique du principe actif normalisé en minuscules, ex: metformin")
    min_age_at_first_start: Optional[int] = Field(default=18, description="Âge minimum requis à la première prise")

class LabFilter(BaseModel):
    loinc_code: str = Field(description="Code LOINC officiel du test, ex: 4548-4")
    operator: Literal[">", ">=", "<", "<=", "="] = Field(description="Opérateur de comparaison numérique")
    value: float = Field(description="Valeur seuil du résultat de laboratoire")
    unit: str = Field(default="%", description="Unité standardisée attendue")
    after_medication_start: bool = Field(default=True, description="Impose que le test soit strictement postérieur au traitement")

class ClinicalQuerySpec(BaseModel):
    intent: Literal["count_patients"] = Field(description="Intention analytique exclusive autorisée")
    diagnosis: Optional[DiagnosisFilter] = None
    medication: Optional[MedicationFilter] = None
    lab: Optional[LabFilter] = None
```

## **Mécanisme du Graphe LangGraph**

1. **Nœud `generate_spec`** : Utilise `ChatGoogleGenerativeAI(model="gemini-1.5-pro")` configuré avec `.with_structured_output(ClinicalQuerySpec, method="json_schema", include_raw=True)`. Transforme la chaîne textuelle de la question clinique en payload JSON structuré.  
2. **Nœud `validate_spec`** : Vérifie la stricte conformité Pydantic et rejette formellement toute inclusion de projections individuelles (interdiction de sélectionner des colonnes individuelles, vérification que l'intention est un décompte global de population).  
3. **Nœud `auto_repair`** : Conditionné aux échecs de validation (`retries < 3`). Capture le message d'erreur d'invalidation (Pydantic ValidationError) ainsi que le JSON défaillant, et formule un prompt système demandant à Gemini d'adapter sa réponse pour respecter la contrainte violée.  
4. **Nœud `execute_sql`** : Traduit l'instance `ClinicalQuerySpec` validée en une instruction SQL paramétrée exécutée sur DuckDB. Aucune concaténation brute de chaîne n'est tolérée afin d'empêcher les injections SQL.  
5. **Nœud `privacy_gate`** : Examine le résultat du comptage. Si l'effectif obtenu est compris entre 1 et 9 inclus (`0 < count < 10`), la valeur réelle est supprimée et remplacée par une erreur explicite de protection de cohorte (`HTTP 403 : Suppressed: cohort size < 10`).

# **6\. API FastAPI & Protection des Données**

## **Spécification des Endpoints**

```
GET  /health              -> État opérationnel, intégrité DuckDB, volumétrie des tables
GET  /research-question   -> Exécute la requête officielle paramétrée et renvoie le compte exact + audit
POST /query/count         -> Exécute une requête à partir d'un objet ClinicalQuerySpec validé
POST /query/ask           -> Reçoit {"prompt": str}, traverse le graphe LangGraph (auto_repair inclus)
GET  /audit/report        -> Métriques d'ingestion et synthèse chiffrée de quarantine_log (zéro PII)
```

## **Modélisation des Attaques par Recoupement (*Differencing Attacks*)**

Le document `docs/differencing_attacks.md` doit formaliser les risques de ré-identification liés à l'exécution de requêtes successives :

* **Mécanisme d'Attaque** : Une attaque par différenciation survient lorsqu'un attaquant soumet deux requêtes larges dont l'intersection isole un unique individu :  
  \$\$\\Delta \= \\text{Count}(C) \- \\text{Count}(C \\land \\neg \\text{Cible}) \= 1\$\$  
* **Contre-mesures Implémentées & Recommandées** :  
  * *Seuil de K-Anonymat Strict* : Tout résultat où le décompte est \$\< 10\$ est formellement bloqué par l'API.  
  * *Vérification de Différence d'Ensembles* : Analyse d'historique de session détectant si deux requêtes consécutives d'un même utilisateur génèrent un delta \$\|Q\_1 \- Q\_2\| \< 10\$.  
  * *Perturbation Aléatoire (Confidentialité Différentielle)* : Injection optionnelle d'un bruit calibré selon le mécanisme de Laplace :  
    \$\$M(D) \= f(D) \+ \\text{Lap}\\left(\\frac{\\Delta f}{\\epsilon}\\right)\$\$  
    où \$\\Delta f \= 1\$ pour un décompte et \$\\epsilon\$ représente le budget de confidentialité consommé par requête.

# **7\. Plan de Tests "Break Your Own Pipeline"**

Une suite de tests automatisés basée sur `pytest` valide la résilience du système face à des anomalies injectées dans des jeux de données temporaires créés à l'exécution.

```py
# Emplacement : tests/test_bad_inputs.py
import pytest
from src.pipeline.ingest import run_pipeline

def test_invalid_hba1c_unit_handling(tmp_path):
    """Cas 1 : Résultat LOINC 4548-4 en mmol/mol au lieu de % -> vérifié converti ou consigné en quarantaine."""
    ...

def test_impossible_dates_rejection(tmp_path):
    """Cas 2 : Dates invalides (2029-02-30) ou incohérentes (START antérieur à BIRTHDATE) -> rejetées en quarantaine."""
    ...

def test_orphan_records_quarantine(tmp_path):
    """Cas 3 : Observation rattachée à un UUID patient absent de patients.csv -> rejetée pour rupture de FK."""
    ...

def test_privacy_gate_threshold_suppression(client):
    """Cas 4 : Requête API ciblant une sous-population isolée (< 10 patients) -> bloquée HTTP 403."""
    ...

def test_langgraph_llm_auto_repair(mocker):
    """Cas 5 : Payload LLM initialement invalide -> réparé avec succès par le nœud auto_repair via LangGraph."""
    ...
```

# **8\. Commande d'Exécution & Livrables Finaux**

## **Exécution Standard**

Le projet s'exécute exclusivement via le gestionnaire d'environnement moderne `uv` :

```
# Installation des dépendances verrouillées
uv sync

# Lancement du pipeline complet de bout en bout
uv run python -m src.cli --data-dir ./coherent-clinical-data-csv

# Démarrage du serveur API
uv run uvicorn src.api.main:app --host 0.0.0.0 --port 8000
```

## **Exigences Impératives de Livraison**

1. **Hygiène du Dépôt** : Aucun fichier CSV volumineux, base DuckDB locale temporaire ou secret ne doit figurer dans l'historique Git. Le fichier `.gitignore` doit obligatoirement exclure :

```
*.zip
*.csv
*.duckdb
.env
coherent-clinical-data-csv/
__pycache__/
node_modules/
.next/
```

2. **Configuration Sécurisée** : Fournir un modèle `.env.example` documentant les variables nécessaires :

```
GOOGLE_API_KEY="AIzaSy..."
HMAC_SECRET_SALT="random_secure_hex_salt"
DUCKDB_PATH="clinical_data.duckdb"
SUPABASE_URL="https://xyzcompany.supabase.co"
SUPABASE_SERVICE_ROLE_KEY="eyJhbGciOiJIUzI1NiIsIn..." # Uniquement backend/CLI (jamais côté frontend public)
DATABASE_URL="postgresql://postgres:password@db.xyzcompany.supabase.co:5432/postgres" # Connexion directe pour batch inserts
```

3. **Journal d'Assistance IA (`docs/DESIGN_AND_AI_LOG.md`)** :  
   Consigner au fil de l'eau un rapport honnête et critique d'utilisation de l'IA générative :  
   * Parties du code générées automatiquement par le modèle.  
   * Hallucinations, régressions ou incohérences identifiées lors des phases de génération.  
   * Arbitrages manuels, corrections apportées et prompts de cadrage ayant permis d'aboutir à l'architecture finale.

# **9\. Tableau de Suivi d'Avancement (Tracker 24h)**

Ce tableau de bord récapitule la feuille de route opérationnelle du projet et les points de contrôle associés à chaque jalon.

| Phase | Tâche | Livrable / Commande de vérification | Statut |
| :---- | :---- | :---- | :---- |
| **Phase 0 — Préparation** | Extraction des données dans `./coherent-clinical-data-csv`, configuration stricte de `.gitignore` (`*.zip`, CSV, duckdb, `.env`), formalisation de `SPEC.md`. | `uv sync` && `git status` (zéro donnée brute suivie) | \[x\] Prêt |
| **Phase 1 — Pipeline Déterministe** | Implémentation DuckDB : `ingest.py` (quarantine), `normalize.py` (dates, metformine, % HbA1c, doublons, FK), `privacy.py` (HMAC-SHA256, shift-dates), `metrics.py`, `cli.py`. | `uv run python -m src.cli --data-dir ./coherent-clinical-data-csv` | \[ \] À faire |
| **Phase 2 — Break Your Pipeline** | Écriture des scénarios de test : unité HbA1c invalide, dates impossibles, clé orpheline, suppression de cohorte \< 10\. | `uv run pytest tests/test_bad_inputs.py` | \[ \] À faire |
| **Phase 3 — Couche IA & Auto-Repair** | Schémas Pydantic (`query_spec.py`) et graphe LangGraph (`query_graph.py`) avec boucle de correction `auto_repair` (max 3 itérations). | `uv run pytest tests/test_pipeline.py -k langgraph` | \[ \] À faire |
| **Phase 4 — API FastAPI** | Endpoints REST (`/health`, `/research-question`, `/query/count`, `/query/ask`, `/audit/report`) \+ Privacy Gate. | `uv run uvicorn src.api.main:app` && `curl http://localhost:8000/health` | \[ \] À faire |
| **Phase 5 — Supabase & Vercel** | Création des tables pseudonymisées et synchronisation par lots (`sync_supabase.py`). Déploiement du frontend Next.js sur Vercel avec variables d'environnement. | `uv run python -m src.pipeline.sync_supabase` && URL de production Vercel active | \[ \] À faire |
| **Phase 6 — Docs & Soumission** | Rédaction de `DESIGN_AND_AI_LOG.md`, `differencing_attacks.md`, enregistrement démo vidéo/CLI et contrôle d'absence totale de secrets/PII. | `git log -p` (audit final) && Soumission formulaire hackathon | \[ \] À faire |

