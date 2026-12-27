"use client";

import { useState } from "react";
import { apiRequest } from "@/lib/api";

const formatNumber = new Intl.NumberFormat("fr-FR");

export default function QueryForm() {
  const [prompt, setPrompt] = useState("");
  const [state, setState] = useState({ status: "idle" });

  async function handleSubmit(event) {
    event.preventDefault();
    setState({ status: "loading" });
    try {
      const result = await apiRequest("/query/ask", {
        method: "POST",
        body: JSON.stringify({ prompt }),
      });
      setState({
        status: "success",
        count: result.count ?? result.patient_count,
        retries: result.retries,
      });
    } catch (error) {
      if (error.status === 403) {
        setState({
          status: "privacy",
          message: error.message || "Suppressed: cohort size < 10",
        });
      } else {
        setState({
          status: "error",
          message: error.message || "La requête n’a pas pu être exécutée.",
        });
      }
    }
  }

  return (
    <section className="query-panel" aria-labelledby="query-title">
      <p className="section-kicker">Requête en langage naturel</p>
      <h2 id="query-title">Demandez une cohorte.</h2>
      <p className="query-intro">
        Décrivez les critères cliniques en une phrase. L’API valide la requête avant de compter.
      </p>
      <form onSubmit={handleSubmit}>
        <label htmlFor="clinical-query">Votre question</label>
        <textarea
          id="clinical-query"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          placeholder="Combien de patients diabétiques ont un HbA1c supérieur à 5,7 % après la metformine ?"
          rows={5}
          minLength={3}
          required
        />
        <button type="submit" disabled={state.status === "loading"}>
          {state.status === "loading" ? "Interrogation en cours…" : "Interroger l’API"}
        </button>
      </form>

      {state.status === "success" && (
        <output className="query-result success" aria-live="polite">
          <span>Cohorte autorisée</span>
          <strong>{formatNumber.format(state.count)} patients</strong>
          {state.retries > 0 && <small>Requête corrigée après {state.retries} essai(s).</small>}
        </output>
      )}
      {state.status === "privacy" && (
        <output className="query-result privacy" role="alert">
          <strong>HTTP 403 — {state.message}</strong>
          <span>La cohorte contient moins de 10 patients. Le résultat est masqué pour protéger les personnes.</span>
        </output>
      )}
      {state.status === "error" && (
        <output className="query-result error" role="alert">
          <strong>La requête n’a pas abouti</strong>
          <span>{state.message}</span>
        </output>
      )}
    </section>
  );
}
