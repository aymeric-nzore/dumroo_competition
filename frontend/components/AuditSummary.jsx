const numberFormat = new Intl.NumberFormat("en-US");

const tableLabels = {
  patients: "Patients",
  conditions: "Conditions",
  medications: "Medications",
  observations: "Observations",
};

const ruleLabels = {
  exact_deduplication: "Exact duplicates",
  date_standardization: "Dates normalized",
  metformin_normalization: "Metformin harmonized",
  hba1c_ifcc_to_dcct: "HbA1c converted",
  referential_integrity: "Referential integrity",
  chronology_integrity: "Valid chronology",
  invalid_csv_row: "Rejected CSV rows",
};

function RuleBar({ rule, maximum }) {
  const width = maximum > 0 ? Math.max((rule.affected_rows / maximum) * 100, 2) : 0;
  return (
    <div className="rule-row">
      <span>{ruleLabels[rule.rule_name] || rule.rule_name}</span>
      <div className="rule-track" aria-hidden="true">
        <span style={{ width: `${width}%` }} />
      </div>
      <strong>{numberFormat.format(rule.affected_rows)}</strong>
    </div>
  );
}

export default function AuditSummary({ audit }) {
  if (!audit) {
    return <section className="audit-panel loading-panel">Loading audit report…</section>;
  }

  const tableCounts = audit.table_counts || {};
  const quarantine = audit.quarantine || {};
  const ruleTotals = Object.values(
    (audit.cleaning_audit || []).reduce((totals, rule) => {
      if (!(rule.rule_name in ruleLabels)) return totals;
      totals[rule.rule_name] = {
        rule_name: rule.rule_name,
        affected_rows:
          (totals[rule.rule_name]?.affected_rows || 0) + rule.affected_rows,
      };
      return totals;
    }, {}),
  );
  const rules = Object.values(ruleTotals)
    .filter((rule) => rule.affected_rows > 0)
    .sort((a, b) => b.affected_rows - a.affected_rows)
    .slice(0, 6);
  const maximum = rules.length ? rules[0].affected_rows : 0;
  const quarantineReasons = Object.entries(quarantine.by_reason || {});

  return (
    <section className="audit-panel" aria-labelledby="audit-title">
      <div className="section-heading">
        <div>
          <p className="section-kicker">Data audit</p>
          <h2 id="audit-title">What was cleaned.</h2>
        </div>
        <span className="quarantine-badge">
          {numberFormat.format(quarantine.total_rows || 0)} in quarantine
        </span>
      </div>

      <div className="volume-grid">
        {Object.entries(tableCounts).map(([table, counts]) => (
          <div className="volume-item" key={table}>
            <span>{tableLabels[table] || table}</span>
            <strong>{numberFormat.format(counts.anonymous_rows)}</strong>
            <small>anonymous rows</small>
          </div>
        ))}
      </div>

      <div className="audit-rules">
        <h3>Most active rules</h3>
        {rules.length ? (
          rules.map((rule) => (
            <RuleBar
              key={rule.rule_name}
              rule={rule}
              maximum={maximum}
            />
          ))
        ) : (
          <p>No corrective transformations were necessary.</p>
        )}
      </div>

      <div className="quarantine-detail">
        <h3>Quarantine</h3>
        {quarantineReasons.length ? (
          <ul>
            {quarantineReasons.map(([reason, count]) => (
              <li key={reason}>
                <span>{reason.replaceAll("_", " ")}</span>
                <strong>{numberFormat.format(count)}</strong>
              </li>
            ))}
          </ul>
        ) : (
          <p>No rows were excluded. Source volumes are reconciled with the anonymous tables.</p>
        )}
      </div>
    </section>
  );
}
