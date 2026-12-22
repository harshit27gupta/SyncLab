import { useState } from 'react';
import { replayConfig } from '../lib/workflow.js';
import { Button, Field, Note, Panel } from './ui.jsx';

export default function JourneyPanel({ studio, config }) {
  const { status, disabled, act, setError } = studio;
  const [selected, setSelected] = useState('');
  const [candidate, setCandidate] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const journeys = status?.journeys ?? [];
  const journey = journeys.find((item) => item.id === selected);
  const sameApp = Boolean(
    journey &&
    status?.active_app?.package === journey.app.package &&
    status?.active_app?.sha256 === journey.app.sha256 &&
    status?.active_app?.activity === journey.app.activity,
  );
  const recording = status?.recording !== null && status?.recording !== undefined;

  async function replay(mode) {
    try {
      const body = replayConfig(config, journey, mode, candidate, confirmed);
      setConfirmed(false);
      await act('/api/replay', body);
    } catch (cause) {
      setError(cause.message);
    }
  }

  return (
    <Panel
      id="journey"
      eyebrow="03 · Record & replay"
      title="Discover faults from a clean journey"
      subtitle="Capture actions on a clean proxy, then replay one discovered mutation after resetting the app and backend."
    >
      <div className="row">
        <Button
          disabled={
            disabled ||
            !status?.active_app ||
            status?.mode !== 'manual' ||
            recording ||
            Boolean(config.method)
          }
          onClick={() => act('/api/record/start')}
        >
          Start recording
        </Button>
        <Button disabled={disabled || !recording} onClick={() => act('/api/record/save')}>
          Save journey
        </Button>
        <span className="tag">
          {recording ? `Recording · ${status.recording} actions` : 'Not recording'}
        </span>
      </div>
      <Field label="Saved journey">
        <select
          value={selected}
          onChange={(event) => {
            setSelected(event.target.value);
            setCandidate('');
            setConfirmed(false);
          }}
        >
          <option value="">Choose recorded journey</option>
          {journeys.map((item) => (
            <option key={item.id} value={item.id}>
              {item.app.package} · {item.steps} actions · {item.candidates.length} targets
            </option>
          ))}
        </select>
      </Field>
      <Field label="Discovered successful mutation">
        <select
          value={candidate}
          disabled={!journey}
          onChange={(event) => {
            setCandidate(event.target.value);
            setConfirmed(false);
          }}
        >
          <option value="">Select candidate</option>
          {journey?.candidates.map((item, index) => (
            <option value={index} key={`${item.method}-${item.path}-${item.occurrence}`}>
              {item.method} {item.path} · occurrence {item.occurrence}
            </option>
          ))}
        </select>
      </Field>
      {journey && !sameApp && (
        <Note>Install and launch the exact APK associated with this journey before replay.</Note>
      )}
      <label className="checkline">
        <input
          type="checkbox"
          checked={confirmed}
          onChange={(event) => setConfirmed(event.target.checked)}
        />{' '}
        I reset app and test backend to the recording's starting state.
      </label>
      <div className="row">
        <Button
          disabled={disabled || !journey || !confirmed || Boolean(status?.mode) || !sameApp}
          onClick={() => replay('clean')}
        >
          Replay clean
        </Button>
        <Button
          primary
          disabled={
            disabled ||
            !journey ||
            !confirmed ||
            candidate === '' ||
            Boolean(status?.mode) ||
            !sameApp
          }
          onClick={() => replay('fault')}
        >
          Replay selected fault
        </Button>
      </div>
      <Note>
        Replay is coordinate-based; use the same APK and stable layouts. Save the clean trace before
        replay. A missed fault or unavailable oracle is inconclusive.
      </Note>
    </Panel>
  );
}
