class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function request(path, options = {}, responseType = 'json') {
  const response = await fetch(path, { cache: 'no-store', ...options });
  if (!response.ok) {
    const details = await response.json().catch(() => ({}));
    throw new ApiError(details.error ?? `Studio returned HTTP ${response.status}`, response.status);
  }
  return responseType === 'blob' ? response.blob() : response.json();
}

export function getStatus(signal) {
  return request('/api/status', { signal });
}

export function getReport(id, signal) {
  return request(`/api/report/${encodeURIComponent(id)}`, { signal });
}

export function getScreen(signal) {
  return request('/api/screen', { signal }, 'blob');
}

export function sendAction(path, token, body = {}) {
  return request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-SyncLab-Token': token },
    body: JSON.stringify(body),
  });
}

export function uploadApk(file, token) {
  return request('/api/upload', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/vnd.android.package-archive',
      'X-SyncLab-Token': token,
      'X-APK-Filename': encodeURIComponent(file.name),
    },
    body: file,
  });
}
