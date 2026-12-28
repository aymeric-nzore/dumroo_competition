"use client";

import { useEffect, useState } from "react";
import { apiRequest } from "@/lib/api";
import AuditSummary from "@/components/AuditSummary";
import QueryForm from "@/components/QueryForm";
import TrajectoryExplorer from "@/components/TrajectoryExplorer";

const numberFormat = new Intl.NumberFormat("en-US");

export default function Dashboard() {
  const [research, setResearch] = useState(null);
  const [audit, setAudit] = useState(null);
  const [loadError, setLoadError] = useState(null);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const loadSection = (path, onLoad) => {
      apiRequest(path, { signal: controller.signal })
        .then((result) => {
          if (active) onLoad(result);
        })
        .catch((error) => {
          if (active) setLoadError(error.message || "The API is unavailable.");
        });
    };

    loadSection("/research-question", setResearch);
    loadSection("/audit/report", setAudit);

    return () => {
      active = false;
      controller.abort();
    };
  }, []);

  const count = research?.count ?? research?.patient_count;

  return (
    <main className="dashboard">
      <header className="topbar">
        <a className="brand" href="#" aria-label="Dumroo, home">
          dumroo<span>clinical observatory</span>
        </a>
        <span className={`connection-state ${loadError ? "is-offline" : ""}`}>
          {loadError ? "API unavailable" : research ? "Data synchronized" : "Connecting to the API"}
        </span>
      </header>

      <section className="hero" aria-labelledby="hero-title">
        <div className="hero-copy">
          <p className="section-kicker">Official research question</p>
          <h1 id="hero-title">The cohort, without blind spots.</h1>
          <p>
            Adults aged 18 or older at metformin initiation, with diabetes and HbA1c
            greater than 5.7% after initiation.
          </p>
        </div>
        <div className="cohort-card">
          <span>Eligible patients</span>
          <strong data-testid="official-count">{count === undefined ? "—" : numberFormat.format(count)}</strong>
          <small>exact result returned by FastAPI</small>
        </div>
      </section>

      {loadError && (
        <div className="load-error" role="alert">
          <strong>The data could not be loaded.</strong>
          <span>{loadError}</span>
        </div>
      )}

      <div className="content-grid">
        <AuditSummary audit={audit} />
        <QueryForm />
      </div>

      <TrajectoryExplorer />

      <footer className="footer">
        <span>Dumroo clinical platform</span>
        <span>Pseudonymized data · privacy gate active</span>
      </footer>
    </main>
  );
}
