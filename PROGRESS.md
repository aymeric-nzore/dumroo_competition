# Suivi d'avancement

| Phase | Tâche | Livrable / Commande de vérification | Statut |
| :---- | :---- | :---- | :---- |
| **Phase 0 — Préparation** | Extraction des données dans `./coherent-clinical-data-csv`, configuration stricte de `.gitignore` (`*.zip`, CSV, duckdb, `.env`), formalisation de `SPEC.md`. | `uv sync` && `git status` (zéro donnée brute suivie) | [x] Prêt |
| **Phase 1 — Pipeline Déterministe** | Implémentation DuckDB : `ingest.py` (quarantine), `normalize.py` (dates, metformine, % HbA1c, doublons, FK), `privacy.py` (HMAC-SHA256, shift-dates), `metrics.py`, `cli.py`. | `uv run python -m src.cli --data-dir ./coherent-clinical-data-csv/coherent-clinical-data-csv` | [x] Terminé |
| **Phase 2 — Break Your Pipeline** | Écriture des scénarios de test : unité HbA1c invalide, dates impossibles, clé orpheline, suppression de cohorte < 10. | `uv run pytest tests/test_bad_inputs.py` | [x] Terminé |
| **Phase 3 — Couche IA & Auto-Repair** | Schémas Pydantic (`query_spec.py`) et graphe LangGraph (`query_graph.py`) avec boucle de correction `auto_repair` (max 3 itérations). | `uv run pytest tests/test_pipeline.py -k langgraph` | [x] Terminé |
| **Phase 4 — API FastAPI** | Endpoints REST (`/health`, `/research-question`, `/query/count`, `/query/ask`, `/audit/report`) + Privacy Gate. | `uv run uvicorn src.api.main:app` && `curl http://localhost:8000/health` | [x] Terminé |
| **Phase 5 — Supabase & Vercel** | Création des tables pseudonymisées et synchronisation par lots (`sync_supabase.py`). Déploiement du frontend Next.js sur Vercel avec variables d'environnement. | `uv run python -m src.pipeline.sync_supabase` && URL de production Vercel active | [ ] À faire |
| **Phase 6 — Docs & Soumission** | Rédaction de `DESIGN_AND_AI_LOG.md`, `differencing_attacks.md`, enregistrement démo vidéo/CLI et contrôle d'absence totale de secrets/PII. | `git log -p` (audit final) && Soumission formulaire hackathon | [ ] À faire |
