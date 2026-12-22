import { validateConfig } from '../lib/workflow.js';
import { Button, Field, Note, Panel } from './ui.jsx';

export default function ProxyPanel({ studio, config, setConfig }) {
  const { status, disabled, act, setError } = studio;
  const update = (key) => (event) =>
    setConfig((previous) => ({ ...previous, [key]: event.target.value }));
  async function start() {
    const error = validateConfig(config);
    if (error) setError(error);
    else await act('/api/manual/start', config);
  }
  return (
    <Panel
      id="proxy"
      eyebrow="02 · Transport"
      title="Configure local proxy"
      subtitle="Withhold successful responses only after the upstream operation completes."
    >
      <Field label="Local test backend port">
        <input
          type="number"
          min="1024"
          max="65535"
          value={config.upstream}
          onChange={update('upstream')}
        />
      </Field>
      <div className="endpoint">
        <span>App endpoint</span>
        <code>http://10.0.2.2:18777</code>
      </div>
      <Field label="Mutation">
        <select value={config.method} onChange={update('method')}>
          <option value="">Clean capture (no fault)</option>
          {['POST', 'PUT', 'PATCH', 'DELETE'].map((method) => (
            <option key={method}>{method}</option>
          ))}
        </select>
      </Field>
      {config.method && (
        <>
          <Field label="Exact request path">
            <input value={config.path} onChange={update('path')} />
          </Field>
          <Field label="Successful response occurrence">
            <input
              type="number"
              min="1"
              max="100"
              value={config.occurrence}
              onChange={update('occurrence')}
            />
          </Field>
        </>
      )}
      <details>
        <summary>Optional independent backend assertion</summary>
        <p>Compare a direct read-only JSON GET before and after one intended operation.</p>
        <Field label="GET path (blank disables)">
          <input
            placeholder="/api/orders"
            value={config.oracle_path}
            onChange={update('oracle_path')}
          />
        </Field>
        <Field label="Nested list key (blank = root array)">
          <input placeholder="data.orders" value={config.list_key} onChange={update('list_key')} />
        </Field>
        <Field label="Filter field (optional)">
          <input
            placeholder="clientReference"
            value={config.oracle_field}
            onChange={update('oracle_field')}
          />
        </Field>
        <Field label="Filter value">
          <input
            placeholder="synclab-test-001"
            value={config.oracle_value}
            onChange={update('oracle_value')}
          />
        </Field>
        <Field label="Expected count delta">
          <input
            type="number"
            min="0"
            max="10000"
            value={config.expected_delta}
            onChange={update('expected_delta')}
          />
        </Field>
      </details>
      <div className="row">
        <Button
          primary
          disabled={disabled || !status?.device || Boolean(status?.mode)}
          onClick={start}
        >
          Start proxy
        </Button>
        <Button
          disabled={disabled || status?.mode !== 'manual' || status?.recording !== null}
          onClick={() => act('/api/manual/save')}
        >
          Save trace &amp; stop
        </Button>
      </div>
      <Note>
        Repeated requests do not prove duplicate persisted data. A direct count assertion verifies
        the backend outcome.
      </Note>
    </Panel>
  );
}
