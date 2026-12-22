import { useEffect, useRef, useState } from 'react';
import { getScreen } from '../lib/api.js';
import { imageCoordinates } from '../lib/workflow.js';
import { Button, Field, Panel } from './ui.jsx';
import WebRtcPreview from './WebRtcPreview.jsx';

export default function DeviceView({ studio }) {
  const { status, disabled, act, setError } = studio;
  const [image, setImage] = useState('');
  const [text, setText] = useState('');
  const url = useRef('');
  const controller = useRef(null);
  const device = Boolean(status?.device);

  useEffect(() => {
    return () => {
      controller.current?.abort();
      if (url.current) URL.revokeObjectURL(url.current);
    };
  }, []);

  async function refresh() {
    controller.current?.abort();
    const next = new AbortController();
    controller.current = next;
    try {
      const blob = await getScreen(next.signal);
      if (next.signal.aborted) return;
      if (url.current) URL.revokeObjectURL(url.current);
      url.current = URL.createObjectURL(blob);
      setImage(url.current);
    } catch (cause) {
      if (cause.name !== 'AbortError') setError(cause.message);
    }
  }

  async function input(path, data) {
    if (disabled || !device) return;
    const result = await act(path, data);
    if (result) refresh();
  }

  return (
    <Panel eyebrow="Live device" title="Android preview">
      {status?.hosted && device ? (
        <WebRtcPreview studio={studio} />
      ) : (
        <div className="device-frame">
          {device && image ? (
            <img
              src={image}
              alt="Dedicated Android emulator. Click a point to tap it."
              onClick={(event) => input('/api/tap', imageCoordinates(event.currentTarget, event))}
            />
          ) : (
            <div className="empty">
              <span className="phone-outline">▯</span>
              <strong>{device ? 'Device ready to view' : 'Emulator stopped'}</strong>
              <span>
                {device
                  ? 'Refresh to capture the actual screen.'
                  : 'Start the dedicated emulator, then open your app.'}
              </span>
            </div>
          )}
        </div>
      )}
      <div className="row">
        <Button disabled={disabled || !device || status?.hosted} onClick={refresh}>
          Refresh screen
        </Button>
        <Button disabled={disabled || !device} onClick={() => input('/api/back', {})}>
          Back
        </Button>
      </div>
      <Field label="Enter text in focused field">
        <input
          maxLength={120}
          value={text}
          placeholder="Synthetic input only"
          onChange={(event) => setText(event.target.value)}
        />
      </Field>
      <Button
        disabled={disabled || !device || !text.trim()}
        onClick={() => input('/api/text', { text })}
      >
        Type text
      </Button>
    </Panel>
  );
}
