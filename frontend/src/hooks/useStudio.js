import { useCallback, useEffect, useRef, useState } from 'react';
import { getStatus, sendAction, uploadApk as sendApk } from '../lib/api.js';

const POLL_INTERVAL = 1500;

export function useStudio() {
  const [status, setStatus] = useState(null);
  const [connected, setConnected] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const token = useRef('');
  const requestInFlight = useRef(false);

  const refresh = useCallback(async (signal) => {
    try {
      const next = await getStatus(signal);
      token.current = next.token;
      setStatus(next);
      setConnected(true);
    } catch (cause) {
      if (cause.name !== 'AbortError') setConnected(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function poll() {
      await refresh(controller.signal);
      if (!controller.signal.aborted) timer = setTimeout(poll, POLL_INTERVAL);
    }
    poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [refresh]);

  const execute = useCallback(
    async (operation) => {
      if (requestInFlight.current || !token.current) return null;
      requestInFlight.current = true;
      setPending(true);
      setError('');
      try {
        const result = await operation(token.current);
        await refresh();
        return result;
      } catch (cause) {
        setError(cause.message);
        return null;
      } finally {
        requestInFlight.current = false;
        setPending(false);
      }
    },
    [refresh],
  );

  const act = useCallback(
    (path, data = {}) => execute((csrf) => sendAction(path, csrf, data)),
    [execute],
  );
  const upload = useCallback((file) => execute((csrf) => sendApk(file, csrf)), [execute]);

  return {
    status,
    connected,
    disabled: !connected || pending || Boolean(status?.busy),
    error,
    setError,
    act,
    upload,
  };
}
