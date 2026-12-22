import { useState } from 'react';
import { useStudio } from './hooks/useStudio.js';
import { useReport } from './hooks/useReport.js';
import { DEFAULT_CONFIG, traceFor } from './lib/workflow.js';
import Onboarding from './components/Onboarding.jsx';
import DevicePanel from './components/DevicePanel.jsx';
import ProxyPanel from './components/ProxyPanel.jsx';
import DeviceView from './components/DeviceView.jsx';
import JourneyPanel from './components/JourneyPanel.jsx';
import EvidencePanel from './components/EvidencePanel.jsx';
import TracePanel from './components/TracePanel.jsx';
import DemoPanel from './components/DemoPanel.jsx';

export default function App() {
  const studio = useStudio();
  const { status, connected, error } = studio;
  const [config, setConfig] = useState({ ...DEFAULT_CONFIG });
  const [selected, setSelected] = useState('');
  const historical = useReport(selected);
  const report = selected ? historical.data : status?.report;

  return (
    <>
      <header className="app-header">
        <div className="brand">
          <span className="brand-mark">◈</span>
          <strong>SyncLab</strong>
          <span className="brand-division">Studio</span>
        </div>
        <div className="header-meta">
          <span className="live-dot" /> Android resilience lab
        </div>
        <span className="local-label">
          {status?.hosted ? 'Private hosted worker' : 'Private local workspace'}
        </span>
      </header>
      <main className="workspace">
        <Onboarding status={status} connected={connected} />
        <div className="engine-status" aria-live="polite">
          <span className="eyebrow">Engine status</span>
          <span role={error ? 'alert' : 'status'} className={error ? 'error' : ''}>
            {error || (!connected ? 'Connecting to local engine…' : status?.message)}
          </span>
        </div>
        <div className="workspace-grid">
          <aside className="controls">
            <DevicePanel studio={studio} />
            <ProxyPanel studio={studio} config={config} setConfig={setConfig} />
          </aside>
          <div className="content">
            {!status?.hosted && <DemoPanel studio={studio} selectReport={setSelected} />}
            <div className="split">
              <DeviceView
                key={
                  status?.hosted
                    ? (status.sessions.find((job) => job.state === 'ready')?.id ?? 'waiting')
                    : status?.device
                      ? (status?.active_app?.sha256 ?? 'device')
                      : 'stopped'
                }
                studio={studio}
              />
              <EvidencePanel
                status={status}
                selected={selected}
                setSelected={setSelected}
                report={report}
                reportError={historical.error}
              />
            </div>
            <JourneyPanel studio={studio} config={config} />
            <TracePanel
              events={traceFor(status, selected, historical.data)}
              historical={Boolean(selected)}
            />
          </div>
        </div>
      </main>
      <footer>
        SyncLab Studio · HTTP debug endpoints only · no TLS interception · no production traffic
      </footer>
    </>
  );
}
