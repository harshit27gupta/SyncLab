import { useEffect, useState } from 'react';
import { getReport } from '../lib/api.js';

export function useReport(id) {
  const [result, setResult] = useState({ id: '', data: null, error: '' });

  useEffect(() => {
    if (!id) return undefined;
    const controller = new AbortController();
    getReport(id, controller.signal)
      .then((data) => setResult({ id, data, error: '' }))
      .catch((cause) => {
        if (cause.name !== 'AbortError') setResult({ id, data: null, error: cause.message });
      });
    return () => controller.abort();
  }, [id]);

  return result.id === id ? result : { id, data: null, error: '' };
}
