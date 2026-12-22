import { Button, Panel } from './ui.jsx';
import { verdictLabel } from '../lib/workflow.js';

export default function DemoPanel({ studio, selectReport }) {
  const { status, disabled, act } = studio;
  return (
    <>
      {status?.fixture_ready !== undefined && (
        <Panel
          eyebrow="Start here"
          title="FreshCart resilience demo"
          subtitle="Compare an original and corrected local checkout fixture. Each test executes against the dedicated emulator and a temporary SQLite backend."
        >
          <Button
            primary
            disabled={disabled || !status.fixture_ready || Boolean(status.device)}
            onClick={() => act('/api/showcase')}
          >
            Run comparison demo
          </Button>
          {!status.fixture_ready && (
            <p>Build both fixture APK variants to enable the demo. See the project README.</p>
          )}
          {status.showcase?.length > 0 && (
            <div className="demo-results">
              {status.showcase.map((run) => (
                <button
                  key={run.id}
                  type="button"
                  className="demo-result"
                  onClick={() => selectReport(run.id)}
                >
                  <span>
                    {run.build} · {run.mode}
                  </span>
                  <strong>{run.delta} persisted</strong>
                  <small className={run.verdict === 'pass' ? 'success-text' : 'warning-text'}>
                    {verdictLabel(run.verdict)}
                  </small>
                </button>
              ))}
            </div>
          )}
        </Panel>
      )}
      <Panel
        eyebrow="Independent adapter"
        title="Grocy · shopping list"
        subtitle="Optional upstream Android app with a local synthetic backend. Runs start and stop the isolated emulator."
      >
        <div className="row">
          <Button
            disabled={disabled || status?.grocy_ready === false || Boolean(status?.device)}
            onClick={() => act('/api/demo', { mode: 'baseline' })}
          >
            Run clean control
          </Button>
          <Button
            disabled={disabled || status?.grocy_ready === false || Boolean(status?.device)}
            onClick={() => act('/api/demo', { mode: 'fault' })}
          >
            Run lost-response test
          </Button>
        </div>
        {status?.grocy_ready === false && <p>Optional Grocy fixture is not set up locally.</p>}
      </Panel>
    </>
  );
}
