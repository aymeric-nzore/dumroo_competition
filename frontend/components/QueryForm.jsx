"use client";

import { useState } from "react";
import { apiRequest } from "@/lib/api";

const formatNumber = new Intl.NumberFormat("en-US");

const PRESET_QUESTIONS = [
  {
    label: "Official question",
    prompt:
      "How many patients aged 18 or older at metformin initiation, with type 2 diabetes, had at least one HbA1c test greater than 5.7% after their first metformin start?",
  },
  {
    label: "Diabetes - broad cohort",
    prompt: "How many patients have the SNOMED 44054006 diagnosis (diabetes)?",
  },
  {
    label: "Restrictive cohort",
    prompt: "How many patients had an HbA1c strictly greater than 999%?",
  },
];

function getInterpretedFilters(querySpec) {
  const filters = [];
  const diagnosis = querySpec?.diagnosis;
  const medication = querySpec?.medication;
  const lab = querySpec?.lab;

  if (diagnosis) {
    filters.push({
      label: "Diagnosis",
      value: diagnosis.description || diagnosis.snomed_code,
      detail: diagnosis.description ? diagnosis.snomed_code : null,
    });
  }
  if (medication) {
    filters.push({
      label: "Medication",
      value: medication.generic_name,
      detail:
        medication.min_age_at_first_start === null ||
        medication.min_age_at_first_start === undefined
          ? null
          : `Age ≥ ${medication.min_age_at_first_start} at first start`,
    });
  }
  if (lab) {
    filters.push({
      label: "Lab",
      value: `${lab.loinc_code} ${lab.operator} ${lab.value}${lab.unit ? ` ${lab.unit}` : ""}`,
      detail: lab.after_medication_start ? "After first metformin start" : null,
    });
  }
  return filters;
}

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
        retries: result.retries ?? 0,
        querySpec: result.query_spec,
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
          message: error.message || "The request could not be executed.",
        });
      }
    }
  }

  const interpretedFilters = getInterpretedFilters(state.querySpec);

  return (
    <section className="query-panel" aria-labelledby="query-title">
      <p className="section-kicker">Natural-language query</p>
      <h2 id="query-title">Ask for a cohort.</h2>
      <p className="query-intro">
        Describe the clinical criteria in one sentence. The API validates the query before counting.
      </p>
      <div className="preset-questions" role="group" aria-label="Preset questions">
        <span className="preset-label">Preset questions</span>
        <div className="preset-list">
          {PRESET_QUESTIONS.map((question) => (
            <button
              key={question.label}
              type="button"
              className="preset-button"
              disabled={state.status === "loading"}
              onClick={() => {
                setPrompt(question.prompt);
                setState({ status: "idle" });
              }}
            >
              {question.label}
            </button>
          ))}
        </div>
      </div>
      <form onSubmit={handleSubmit}>
        <label htmlFor="clinical-query">Your question</label>
        <textarea
          id="clinical-query"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          placeholder="How many patients with diabetes had an HbA1c greater than 5.7% after metformin?"
          rows={5}
          minLength={3}
          required
        />
        <button type="submit" disabled={state.status === "loading"}>
          {state.status === "loading" ? "Querying the API…" : "Query the API"}
        </button>
      </form>

      {state.status === "success" && (
        <output className="query-result success" aria-live="polite">
          <span>Authorized cohort</span>
          <strong>{formatNumber.format(state.count)} patients</strong>
          {interpretedFilters.length > 0 && (
            <div className="interpreted-filters">
              <span>Interpreted filters</span>
              <dl>
                {interpretedFilters.map((filter) => (
                  <div key={filter.label}>
                    <dt>{filter.label}</dt>
                    <dd>
                      {filter.value}
                      {filter.detail && <small>{filter.detail}</small>}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
          <small>
            {state.retries === 0
              ? "Validated on first attempt"
              : `Auto-repaired after ${state.retries} attempt(s)`}
          </small>
        </output>
      )}
      {state.status === "privacy" && (
        <output className="query-result privacy" role="alert">
          <strong>HTTP 403 — {state.message}</strong>
          <span>The cohort contains fewer than 10 patients. The result is suppressed to protect individuals.</span>
        </output>
      )}
      {state.status === "error" && (
        <output className="query-result error" role="alert">
          <strong>The request failed</strong>
          <span>{state.message}</span>
        </output>
      )}
    </section>
  );
}
