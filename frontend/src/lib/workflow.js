export const DEFAULT_CONFIG = {
  upstream: '8080',
  method: '',
  path: '/api/orders',
  occurrence: '1',
  oracle_path: '',
  list_key: '',
  oracle_field: '',
  oracle_value: '',
  expected_delta: '1',
};

export function validateApk(file) {
  if (!file || !file.name.toLowerCase().endsWith('.apk')) {
    return 'Choose a single Android APK.';
  }
  if (file.size === 0 || file.size > 200 * 1024 * 1024) {
    return 'The APK must be between 1 byte and 200 MiB.';
  }
  return null;
}

export function validateConfig(config, { replay = false } = {}) {
  const port = Number(config.upstream);
  if (
    !Number.isInteger(port) ||
    port < 1024 ||
    port > 65535 ||
    [5037, 5590, 18777, 18778].includes(port)
  ) {
    return 'Choose a separate test backend port between 1024 and 65535.';
  }
  if (!replay && config.method) {
    if (!/^\/(?!\/)[^?#]*$/.test(config.path)) {
      return 'Enter an exact request path without a query string.';
    }
    const occurrence = Number(config.occurrence);
    if (!Number.isInteger(occurrence) || occurrence < 1 || occurrence > 100) {
      return 'Occurrence must be an integer between 1 and 100.';
    }
  }
  if (config.oracle_path) {
    if (!/^\/(?!\/)[a-zA-Z0-9_./-]{0,200}$/.test(config.oracle_path)) {
      return 'Use a local read-only GET path without a query string.';
    }
    const delta = Number(config.expected_delta);
    if (!Number.isInteger(delta) || delta < 0 || delta > 10000) {
      return 'Expected count delta must be an integer between 0 and 10000.';
    }
  }
  return null;
}

export function replayConfig(config, journey, mode, candidate, resetConfirmed) {
  if (!journey) throw new Error('Choose a saved journey.');
  if (!resetConfirmed) throw new Error('Reset the app and backend before replay.');
  if (mode === 'fault' && (candidate === '' || !journey.candidates[Number(candidate)])) {
    throw new Error('Choose a discovered mutation.');
  }
  const invalid = validateConfig(config, { replay: true });
  if (invalid) throw new Error(invalid);
  return { ...config, id: journey.id, mode, candidate, reset_confirmed: true };
}

export function imageCoordinates(image, point) {
  const rect = image.getBoundingClientRect();
  const width = image.videoWidth || image.naturalWidth;
  const height = image.videoHeight || image.naturalHeight;
  return {
    x: Math.max(
      0,
      Math.min(width - 1, Math.round(((point.clientX - rect.left) * width) / rect.width)),
    ),
    y: Math.max(
      0,
      Math.min(height - 1, Math.round(((point.clientY - rect.top) * height) / rect.height)),
    ),
  };
}

export function traceFor(status, selectedReportId, selectedReport) {
  // An explicitly selected historical report must never borrow events from a live run.
  if (selectedReportId) return selectedReport?.post_events ?? [];
  return status?.mode ? (status.events ?? []) : (status?.report?.post_events ?? []);
}

export function stepFor(status) {
  if (!status?.device) return 0;
  if (!status.active_app) return 1;
  if (status.recording !== null && status.recording !== undefined) return 3;
  if (!status.mode) return status.journeys?.length ? 4 : 2;
  return 3;
}

export function verdictLabel(verdict) {
  return verdict?.replaceAll('_', ' ').toUpperCase() ?? 'UNKNOWN';
}
