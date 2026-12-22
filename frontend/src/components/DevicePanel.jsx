import { useState } from 'react';
import { validateApk } from '../lib/workflow.js';
import { Button, Field, Note, Panel } from './ui.jsx';

export default function DevicePanel({ studio }) {
  const { status, disabled, act, upload } = studio;
  const [chosen, setChosen] = useState('');
  const [uploadMessage, setUploadMessage] = useState('');
  const [dragging, setDragging] = useState(false);
  const uploads = status?.uploads ?? [];
  const selected = uploads.find((item) => item.id === chosen) ?? uploads[0];

  async function handleUpload(file) {
    if (disabled) return;
    const invalid = validateApk(file);
    if (invalid) {
      setUploadMessage(invalid);
      return;
    }
    setUploadMessage(`Inspecting ${file.name}…`);
    const result = await upload(file);
    if (result) {
      setChosen(result.id);
      setUploadMessage('APK inspection complete.');
    } else {
      setUploadMessage('Upload did not complete. Check the engine message.');
    }
  }

  async function removeUpload() {
    if (
      selected &&
      window.confirm('Remove this local APK upload? The installed app is not uninstalled.')
    ) {
      await act('/api/upload/delete', { id: selected.id });
    }
  }

  return (
    <Panel
      id="device"
      eyebrow="01 · Target"
      title="Dedicated Android"
      subtitle="SyncLab_Test_API30 · emulator-5590"
    >
      <div className="row">
        <Button
          primary
          disabled={disabled || Boolean(status?.device) || status?.hosted}
          onClick={() => act('/api/device/start')}
        >
          Start emulator
        </Button>
        <Button disabled={disabled || !status?.device} onClick={() => act('/api/device/stop')}>
          Stop session
        </Button>
      </div>
      <hr />
      <h3>Connect your debug app</h3>
      <label
        className={`dropzone ${dragging ? 'dragging' : ''}`}
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          if (!disabled && event.dataTransfer.files.length === 1)
            handleUpload(event.dataTransfer.files[0]);
          else if (!disabled) setUploadMessage('Choose exactly one APK.');
        }}
      >
        <strong>Drop an APK here</strong>
        <span>or choose a file · up to 200 MiB</span>
        <input
          type="file"
          accept=".apk,application/vnd.android.package-archive"
          disabled={disabled}
          onChange={(event) => {
            handleUpload(event.target.files[0]);
            event.target.value = '';
          }}
        />
      </label>
      {uploadMessage && (
        <p role="status" className="muted">
          {uploadMessage}
        </p>
      )}
      <Field label="Uploaded APKs">
        <select
          disabled={disabled || !uploads.length}
          value={selected?.id ?? ''}
          onChange={(event) => setChosen(event.target.value)}
        >
          {!uploads.length && <option value="">No APK uploaded</option>}
          {uploads.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label} · {item.name}
            </option>
          ))}
        </select>
      </Field>
      {selected && (
        <dl className="metadata">
          <dt>Package</dt>
          <dd>{selected.package}</dd>
          <dt>Version</dt>
          <dd>{selected.version || 'Unknown'}</dd>
          <dt>Manifest</dt>
          <dd>{selected.debuggable ? 'Debuggable' : 'Not marked debuggable'}</dd>
          <dt>Activity</dt>
          <dd>{selected.activity || 'No launcher detected'}</dd>
          <dt>APK</dt>
          <dd>
            {(selected.size / 1048576).toFixed(2)} MiB · SHA-256 {selected.sha256.slice(0, 16)}…
          </dd>
        </dl>
      )}
      <div className="row">
        <Button
          primary
          disabled={
            disabled ||
            (!status?.hosted && !status?.device) ||
            !selected ||
            status?.recording !== null
          }
          onClick={() =>
            act(status?.hosted ? '/api/session/enqueue' : '/api/install', { id: selected.id })
          }
        >
          {status?.hosted ? 'Queue APK session' : 'Install & launch'}
        </Button>
        <Button disabled={disabled || !selected} onClick={removeUpload}>
          Remove upload
        </Button>
        <Button
          disabled={disabled || !status?.active_app || Boolean(status?.mode)}
          onClick={() => act('/api/app/restart')}
        >
          Restart app
        </Button>
      </div>
      {status?.hosted && (
        <section aria-label="Session queue">
          <h3>Single-worker session queue</h3>
          <ul>
            {(status.sessions ?? []).map((session) => (
              <li key={session.id}>
                {session.apk.slice(0, 8)} · {session.state}
                {session.error && `: ${session.error}`}
                {session.state === 'queued' && (
                  <Button
                    disabled={disabled}
                    onClick={() => act('/api/session/cancel', { id: session.id })}
                  >
                    Cancel
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      <Note>
        Only use a trusted, authorized test APK and local synthetic backend. SyncLab never uses
        physical or work devices.
      </Note>
    </Panel>
  );
}
