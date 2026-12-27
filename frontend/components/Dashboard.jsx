"use client";

import { useEffect, useState } from "react";
import { apiRequest } from "@/lib/api";
import AuditSummary from "@/components/AuditSummary";
import QueryForm from "@/components/QueryForm";

const numberFormat = new Intl.NumberFormat("fr-FR");

export default function Dashboard() {
  const [research, setResearch] = useState(null);
  const [audit, setAudit] = useState(null);
  const [loadError, setLoadError] = useState(null);

  useEffect(() => {
    let active = true;
    Promise.all([apiRequest("/research-question"), apiRequest("/audit/report")])
      .then(([researchResult, auditResult]) => {
        if (!active) return;
        setResearch(researchResult);
        setAudit(auditResult);
      })
      .catch((error) => {
        if (active) setLoadError(error.message || "L’API est indisponible.");
      });
    return () => {
      active = false;
    };
  }, []);

  const count = research?.count ?? research?.patient_count;

  return (
    <main className="dashboard">
      <header className="topbar">
        <a className="brand" href="#" aria-label="Dumroo, accueil">
          dumroo<span>clinical observatory</span>
        </a>
        <span className={`connection-state ${loadError ? "is-offline" : ""}`}>
          {loadError ? "API indisponible" : research ? "Données synchronisées" : "Connexion à l’API"}
        </span>
      </header>

      <section className="hero" aria-labelledby="hero-title">
        <div className="hero-copy">
          <p className="section-kicker">Question de recherche officielle</p>
          <h1 id="hero-title">La cohorte, sans zone d’ombre.</h1>
          <p>
            Adultes de 18 ans ou plus au début de la metformine, avec diabète et HbA1c
            supérieur à 5,7 % après l’initiation.
          </p>
        </div>
        <div className="cohort-card">
          <span>Patients éligibles</span>
          <strong data-testid="official-count">{count === undefined ? "—" : numberFormat.format(count)}</strong>
          <small>résultat exact renvoyé par FastAPI</small>
        </div>
      </section>

      {loadError && (
        <div className="load-error" role="alert">
          <strong>Les données ne peuvent pas être chargées.</strong>
          <span>{loadError}</span>
        </div>
      )}

      <div className="content-grid">
        <AuditSummary audit={audit} />
        <QueryForm />
      </div>

      <footer className="footer">
        <span>Dumroo clinical platform</span>
        <span>Données pseudonymisées · privacy gate active</span>
      </footer>
    </main>
  );
}
