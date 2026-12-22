import { stepFor } from '../lib/workflow.js';

const steps = [
  ['Start emulator', 'Create isolated device', '#device'],
  ['Upload APK', 'Install and launch debug app', '#device'],
  ['Set up proxy', 'Connect local test backend', '#proxy'],
  ['Capture journey', 'Record app actions', '#journey'],
  ['Replay and verify', 'Inspect fault and state evidence', '#evidence'],
];

export default function Onboarding({ status, connected }) {
  const active = stepFor(status);
  const guide = status?.hosted
    ? [
        ['Upload & queue APK', 'Worker boots an isolated Android target', '#device'],
        ['Connect WebRTC', 'Interact with your test app', '#device'],
        ...steps.slice(2),
      ]
    : steps;
  return (
    <div className="workflow">
      <div className="workflow-title">
        <div>
          <span className="eyebrow">Developer workflow</span>
          <h1>Test what survives a network failure.</h1>
          <p>
            Run a real Android app. Capture its requests, replay a fault, and verify persistent
            backend state.
          </p>
        </div>
        <span className={`status-pill ${connected ? 'healthy' : 'offline'}`}>
          <span className="status-dot" />
          {!connected
            ? 'Engine offline'
            : status?.busy
              ? 'Running operation'
              : status?.hosted
                ? 'Hosted worker ready'
                : 'Local engine ready'}
        </span>
      </div>
      <ol className="steps" aria-label="Testing workflow">
        {guide.map(([title, subtitle, href], index) => (
          <li key={title} className={index === active ? 'step active' : 'step'}>
            <a href={href} aria-current={index === active ? 'step' : undefined}>
              <span className="step-number">0{index + 1}</span>
              <span>
                <strong>{title}</strong>
                <small>{subtitle}</small>
              </span>
            </a>
          </li>
        ))}
      </ol>
    </div>
  );
}
