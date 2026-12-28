"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  Rectangle,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiRequest } from "@/lib/api";

const numberFormat = new Intl.NumberFormat("en-US");
const CATEGORY_LABELS = ["< 5.7%", "5.7–7%", "> 7%"];
const DEFAULT_SERIES = {
  median: true,
  iqr: true,
  patients: true,
  low: true,
  middle: true,
  high: true,
};

function categoryFor(period, label) {
  return (
    period.categories?.find((category) => category.category === label) || {
      category: label,
      count: null,
      status: "empty",
      message: "No eligible measurements in this period",
    }
  );
}

function formatKpiValue(kpi, type) {
  if (!kpi || kpi.value === null || kpi.value === undefined) {
    return kpi?.status === "suppressed" ? "Suppressed" : "—";
  }
  if (type === "median") return `${kpi.value}%`;
  if (type === "change") return `${kpi.value > 0 ? "+" : ""}${kpi.value} pts`;
  return numberFormat.format(kpi.value);
}

function formatDecimal(value) {
  return Number(value.toFixed(2)).toString();
}

function getResearchInsights(report) {
  const insights = [];
  const total = report?.kpis?.total_cohort;
  const followUp = report?.kpis?.with_follow_up;
  const periods = report?.periods || [];

  if (total?.status === "ok" && followUp?.status === "ok" && total.value > 0) {
    const rate = ((followUp.value / total.value) * 100).toFixed(1);
    insights.push(
      `HbA1c follow-up rate: ${numberFormat.format(followUp.value)}/${numberFormat.format(total.value)} (${rate}%).`,
    );
  }

  const comparable = periods.filter(
    (period) => period.status === "ok" && typeof period.median === "number",
  );
  if (comparable.length >= 2) {
    const medians = comparable.map((period) => period.median);
    const minimum = Math.min(...medians);
    const maximum = Math.max(...medians);
    insights.push(
      `Observed median HbA1c range across unmasked periods: ${formatDecimal(minimum)}%–${formatDecimal(maximum)}% (spread ${(maximum - minimum).toFixed(2)} points).`,
    );
  }

  const categories = periods.flatMap((period) => period.categories || []);
  const primaryMasked = categories.filter((category) => category.reason === "primary").length;
  const secondaryMasked = categories.filter((category) => category.reason === "secondary").length;
  const suppressedPeriods = periods.filter((period) => period.status === "suppressed").length;
  if (primaryMasked || secondaryMasked || suppressedPeriods) {
    insights.push(
      `Privacy masking: ${primaryMasked} category-period subgroups with < 10 patients are hidden; ${secondaryMasked} additional results use secondary suppression${suppressedPeriods ? ` across ${suppressedPeriods} fully suppressed periods` : ""}.`,
    );
  }

  if (!insights.length) {
    return ["No additional aggregate observations are available for this selection."];
  }
  return insights.slice(0, 3);
}

function KpiCard({ label, detail, kpi, type }) {
  return (
    <article className="trajectory-kpi">
      <span>{label}</span>
      <strong>{formatKpiValue(kpi, type)}</strong>
      <small>{kpi?.message || detail}</small>
    </article>
  );
}

function TrajectoryTooltip({ active, payload }) {
  if (!active || !payload?.length) return null;
  const period = payload[0].payload;
  return (
    <div className="trajectory-tooltip">
      <strong>{period.label}</strong>
      <span>
        {period.period_start} to {period.period_end}
      </span>
      {period.status === "ok" ? (
        <div className="tooltip-stats">
          <span>Median HbA1c: {period.median}%</span>
          <span>
            IQR: {period.q1}%–{period.q3}%
          </span>
          <span>Patients: {numberFormat.format(period.patient_count)}</span>
        </div>
      ) : (
        <p>{period.message}</p>
      )}
      <div className="tooltip-categories">
        {period.categories?.map((category) => (
          <div key={category.category}>
            <span>{category.category}</span>
            <strong>
              {category.status === "ok" ? numberFormat.format(category.count) : category.message}
            </strong>
          </div>
        ))}
      </div>
      <small>
        Latest valid HbA1c per patient and period. Empty periods are not interpolated.
      </small>
    </div>
  );
}

function CategoryBar({ categoryKey, color, ...props }) {
  const status = props.payload?.[`${categoryKey}Status`];
  if (status === "suppressed" || status === "empty") {
    const { x, y, width, parentViewBox } = props;
    if (!parentViewBox || x === null || y === null || !width || !parentViewBox.height) {
      return null;
    }
    const markerHeight = Math.min(6, parentViewBox.height);
    const markerWidth = Math.min(width, 12);
    const markerY = Math.max(parentViewBox.y, y - markerHeight);
    return (
      <rect
        x={x + (width - markerWidth) / 2}
        y={markerY}
        width={markerWidth}
        height={markerHeight}
        fill="url(#category-suppressed-pattern)"
        opacity={status === "empty" ? 0.35 : 0.65}
        pointerEvents="none"
      />
    );
  }
  return <Rectangle {...props} fill={color} />;
}

function categoryShape(categoryKey, color) {
  return (props) => <CategoryBar {...props} categoryKey={categoryKey} color={color} />;
}

function SeriesToggle({ label, checked, onChange }) {
  return (
    <label className="series-toggle">
      <input type="checkbox" checked={checked} onChange={onChange} />
      <span>{label}</span>
    </label>
  );
}

export default function TrajectoryExplorer() {
  const [window, setWindow] = useState("12");
  const [binMonths, setBinMonths] = useState(3);
  const [report, setReport] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [series, setSeries] = useState(DEFAULT_SERIES);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setReport(null);
    apiRequest(`/analytics/trajectory?bin_months=${binMonths}&window=${window}`)
      .then((result) => {
        if (active) setReport(result);
      })
      .catch((requestError) => {
        if (active) setError(requestError.message || "The trajectory could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [binMonths, window]);

  const chartData = useMemo(
    () =>
      (report?.periods || []).map((period) => {
        const low = categoryFor(period, CATEGORY_LABELS[0]);
        const middle = categoryFor(period, CATEGORY_LABELS[1]);
        const high = categoryFor(period, CATEGORY_LABELS[2]);
        return {
          ...period,
          iqrRange: period.status === "ok" ? [period.q1, period.q3] : null,
          patientCount: period.patient_count,
          lowValue: low.count ?? 0,
          lowStatus: low.status,
          middleValue: middle.count ?? 0,
          middleStatus: middle.status,
          highValue: high.count ?? 0,
          highStatus: high.status,
        };
      }),
    [report],
  );

  const insights = useMemo(() => getResearchInsights(report), [report]);

  function toggleSeries(key) {
    setSeries((current) => ({ ...current, [key]: !current[key] }));
  }

  function reset() {
    setWindow("12");
    setBinMonths(3);
    setSeries(DEFAULT_SERIES);
  }

  const visibleCategories = series.low || series.middle || series.high;

  return (
    <section className="trajectory-panel" aria-labelledby="trajectory-title">
      <div className="section-heading">
        <div>
          <p className="section-kicker">Longitudinal view</p>
          <h2 id="trajectory-title">Clinical Trajectory Explorer</h2>
        </div>
        <span className="trajectory-badge">Aggregate only</span>
      </div>
      <p className="trajectory-intro">
        Explore aggregate HbA1c trajectories after metformin initiation. The latest valid
        measurement is retained for each patient and period; empty periods are never interpolated.
      </p>

      <div className="trajectory-controls" aria-label="Trajectory filters">
        <label>
          Time window
          <select value={window} onChange={(event) => setWindow(event.target.value)}>
            <option value="6">Last 6 months</option>
            <option value="12">Last 12 months</option>
            <option value="24">Last 24 months</option>
            <option value="all">All available</option>
          </select>
        </label>
        <label>
          Grouping
          <select
            value={binMonths}
            onChange={(event) => setBinMonths(Number(event.target.value))}
          >
            <option value={3}>3 months</option>
            <option value={6}>6 months</option>
          </select>
        </label>
        <button type="button" onClick={reset}>
          Reset
        </button>
      </div>

      {error && (
        <div className="trajectory-error" role="alert">
          <strong>The trajectory could not be loaded.</strong>
          <span>{error}</span>
        </div>
      )}
      {loading && <p className="trajectory-loading">Loading aggregate trajectory…</p>}

      {report && (
        <>
          <div className="trajectory-kpis">
            <KpiCard
              label="Total cohort"
              detail="Diabetes, metformin and age criteria"
              kpi={report.kpis.total_cohort}
            />
            <KpiCard
              label="Patients with HbA1c follow-up"
              detail="Post-metformin measurements in this window"
              kpi={report.kpis.with_follow_up}
            />
            <KpiCard
              label="Global median"
              detail="Latest valid measurement per patient"
              kpi={report.kpis.global_median}
              type="median"
            />
            <KpiCard
              label="Median change"
              detail="First to last comparable unmasked period"
              kpi={report.kpis.median_change}
              type="change"
            />
          </div>

          <div className="trajectory-series-controls" aria-label="Visible series">
            <SeriesToggle
              label="Median HbA1c"
              checked={series.median}
              onChange={() => toggleSeries("median")}
            />
            <SeriesToggle
              label="IQR 25th–75th"
              checked={series.iqr}
              onChange={() => toggleSeries("iqr")}
            />
            <SeriesToggle
              label="Patients per period"
              checked={series.patients}
              onChange={() => toggleSeries("patients")}
            />
          </div>

          <div className="trajectory-chart-block">
            <div className="chart-heading">
              <h3>Median HbA1c and interquartile range</h3>
              <span>Bars show patients per period</span>
            </div>
            {chartData.length ? (
              <ResponsiveContainer width="100%" height={330}>
                <ComposedChart data={chartData} margin={{ top: 12, right: 8, left: 0, bottom: 4 }}>
                  <CartesianGrid stroke="#d4e2da" vertical={false} />
                  <XAxis dataKey="label" tick={{ fill: "#52716a", fontSize: 11 }} />
                  <YAxis
                    yAxisId="hba1c"
                    domain={["dataMin - 1", "dataMax + 1"]}
                    tick={{ fill: "#52716a", fontSize: 11 }}
                    unit="%"
                  />
                  <YAxis
                    yAxisId="count"
                    orientation="right"
                    allowDecimals={false}
                    tick={{ fill: "#52716a", fontSize: 11 }}
                  />
                  <Tooltip content={<TrajectoryTooltip />} />
                  {series.patients && (
                    <Bar
                      yAxisId="count"
                      dataKey="patientCount"
                      name="Patients per period"
                      fill="#dcebe2"
                      radius={[4, 4, 0, 0]}
                      maxBarSize={42}
                    />
                  )}
                  {series.iqr && (
                    <Area
                      yAxisId="hba1c"
                      dataKey="iqrRange"
                      name="IQR 25th–75th"
                      stroke="none"
                      fill="#8fb9a5"
                      fillOpacity={0.42}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                  )}
                  {series.median && (
                    <Line
                      yAxisId="hba1c"
                      type="monotone"
                      dataKey="median"
                      name="Median HbA1c"
                      stroke="#173f43"
                      strokeWidth={2.5}
                      dot={{ r: 3, fill: "#173f43" }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            ) : (
              <p className="trajectory-empty">No periods are available for this selection.</p>
            )}
            <p className="trajectory-note">
              {report.metadata.deduplication_rule} {report.metadata.empty_period_rule}
            </p>
          </div>

          <div className="trajectory-series-controls category-controls" aria-label="Visible categories">
            <SeriesToggle
              label="&lt; 5.7%"
              checked={series.low}
              onChange={() => toggleSeries("low")}
            />
            <SeriesToggle
              label="5.7–7%"
              checked={series.middle}
              onChange={() => toggleSeries("middle")}
            />
            <SeriesToggle
              label="&gt; 7%"
              checked={series.high}
              onChange={() => toggleSeries("high")}
            />
          </div>
          <div className="trajectory-chart-block">
            <div className="chart-heading">
              <h3>Distribution by HbA1c range</h3>
              <span>Small hatched ticks indicate suppressed or empty values</span>
            </div>
            {chartData.length && visibleCategories ? (
              <ResponsiveContainer width="100%" height={300}>
                <BarChart data={chartData} margin={{ top: 12, right: 8, left: 0, bottom: 4 }}>
                  <defs>
                    <pattern
                      id="category-suppressed-pattern"
                      width="6"
                      height="6"
                      patternUnits="userSpaceOnUse"
                      patternTransform="rotate(45)"
                    >
                      <rect width="6" height="6" fill="#e3ece6" />
                      <line x1="0" y1="0" x2="0" y2="6" stroke="#9aaba4" strokeWidth="2" />
                    </pattern>
                  </defs>
                  <CartesianGrid stroke="#d4e2da" vertical={false} />
                  <XAxis dataKey="label" tick={{ fill: "#52716a", fontSize: 11 }} />
                  <YAxis allowDecimals={false} tick={{ fill: "#52716a", fontSize: 11 }} />
                  <Tooltip content={<TrajectoryTooltip />} cursor={{ fill: "transparent" }} />
                  {series.low && (
                    <Bar
                      dataKey="lowValue"
                      name="&lt; 5.7%"
                      fill="#a86f28"
                      shape={categoryShape("low", "#a86f28")}
                      maxBarSize={28}
                      isAnimationActive={false}
                    />
                  )}
                  {series.middle && (
                    <Bar
                      dataKey="middleValue"
                      name="5.7–7%"
                      fill="#4b8580"
                      shape={categoryShape("middle", "#4b8580")}
                      maxBarSize={28}
                      isAnimationActive={false}
                    />
                  )}
                  {series.high && (
                    <Bar
                      dataKey="highValue"
                      name="&gt; 7%"
                      fill="#173f43"
                      shape={categoryShape("high", "#173f43")}
                      maxBarSize={28}
                      isAnimationActive={false}
                    />
                  )}
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <p className="trajectory-empty">
                {chartData.length ? "Select at least one category to display." : "No periods are available for this selection."}
              </p>
            )}
          </div>

          <section className="research-insights" aria-labelledby="research-insights-title">
            <h3 id="research-insights-title">Research Insights</h3>
            <ul>
              {insights.map((insight) => (
                <li key={insight}>{insight}</li>
              ))}
            </ul>
            <p>Deterministic descriptions of aggregate statistics only; no causal claims or medical recommendations.</p>
          </section>
        </>
      )}
    </section>
  );
}
