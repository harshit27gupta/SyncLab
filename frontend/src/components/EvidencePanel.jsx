import { verdictLabel } from '../lib/workflow.js';
import { Panel, Field } from './ui.jsx';

function Outcome({ report }) {
  const pass = report.verdict === 'pass';
  const fail = ['duplicate', 'assertion_failed'].includes(report.verdict);
  const tone = pass ? 'pass' : fail ? 'fail' : 'warning';
  const count = report.assertion?.after ?? report.after?.count;
  const before = report.assertion?.before ?? report.before?.count;
  const expected = report.assertion?.expected_delta;
  const evidence = report.kind === 'independent_app' || report.showcase_capture;
  return (
    <>
      <div className={`verdict ${tone}`}>
        <span>Verdict</span>
        <strong>{verdictLabel(report.verdict)}</strong>
      </div>
      {count !== undefined && (
        <div className="count-grid">
          {before !== undefined && (
            <div>
              <span>Before</span>
              <strong>{before}</strong>
            </div>
          )}
          <div>
            <span>After</span>
            <strong>{count}</strong>
          </div>
          {expected !== undefined && (
            <div>
              <span>Expected delta</span>
              <strong>{expected}</strong>
            </div>
          )}
        </div>
      )}
      {report.assertion && (
        <p>
          Observed delta: <strong>{report.assertion.delta}</strong>
        </p>
      )}
      {report.after?.rows && (
        <p>
          Persisted IDs: <code>{report.after.rows.map((row) => row.id).join(', ')}</code>
        </p>
      )}
      {report.reason && <p>{report.reason}</p>}
      <p>
        Fault applied: <strong>{report.fault_fired ? 'Yes' : 'No'}</strong>
      </p>
      <div className="row">
        <a className="button" href={`/api/report/${report.id}`} download={`${report.id}.json`}>
          Download JSON
        </a>
        {evidence &&
          ['input', 'after'].map((phase) => (
            <a
              key={phase}
              className="button"
              href={`/api/evidence/${report.id}-${phase}.png`}
              target="_blank"
              rel="noreferrer"
            >
              {phase === 'input' ? 'Before action' : 'After action'}
            </a>
          ))}
      </div>
    </>
  );
}

export default function EvidencePanel({ status, selected, setSelected, report, reportError }) {
  return (
    <Panel id="evidence" eyebrow="04 · Evidence" title="Verified backend outcome">
      <Field label="Saved runs">
        <select value={selected} onChange={(event) => setSelected(event.target.value)}>
          <option value="">Latest result</option>
          {status?.history?.map((run) => (
            <option value={run.id} key={run.id}>
              {verdictLabel(run.verdict)} · {run.id}
            </option>
          ))}
        </select>
      </Field>
      {reportError && (
        <p className="error" role="alert">
          {reportError}
        </p>
      )}
      {report ? (
        <Outcome report={report} />
      ) : (
        <p className="empty">
          {selected
            ? 'Loading saved result…'
            : 'No report available. Capture or replay a test to inspect independent evidence.'}
        </p>
      )}
    </Panel>
  );
}
