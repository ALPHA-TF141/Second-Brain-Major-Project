/**
 * Client for the Process Monitor module (backend: app/routes/process.py).
 *
 * The trace stream is Server-Sent Events, not the app's /ws/live socket:
 *   - the monitor needs the COMPLETE ordered stream; /ws/live is advisory and
 *     the shell keeps only the newest 30 messages,
 *   - EventSource reconnects by itself and reports Last-Event-ID, so a dropped
 *     connection resumes without gaps,
 *   - it cannot send an Authorization header, so the JWT goes in the query
 *     string exactly like the existing screenshot <img> URLs already do.
 */
import { apiClient, apiFetch } from './apiClient.js';

async function request(path, options = {}) {
  const response = await apiFetch(`${apiClient.baseUrl}${path}`, options);
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const detail = typeof body?.detail === 'string' ? body.detail : `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return body;
}

function post(path, payload) {
  return request(path, {
    method: 'POST',
    ...(payload !== undefined ? { body: JSON.stringify(payload) } : {})
  });
}

export const processApi = {
  trace: () => request('/api/process/trace'),
  events: (afterId = 0, limit = 200) =>
    request(`/api/process/events?after_id=${afterId}&limit=${limit}`),
  pulse: () => request('/api/process/pulse'),
  probes: (keys = '') => request(`/api/process/probes${keys ? `?keys=${keys}` : ''}`),
  config: () => request('/api/process/config'),
  reset: (pipeline = '') =>
    post(`/api/process/trace/reset${pipeline ? `?pipeline=${encodeURIComponent(pipeline)}` : ''}`),
  step: (stage, frame = null, live = false) =>
    post('/api/process/step', { stage, frame, live }),
  sweep: (live = false) => post(`/api/process/sweep?live=${live ? 'true' : 'false'}`),
  demoData: (count = 3, topic = 'study notes') =>
    post('/api/process/demo-data', { count, topic }),
  screenshotUrl: (id) =>
    `${apiClient.baseUrl}/api/capture/screenshots/${id}/image?token=${encodeURIComponent(apiClient.getToken() || '')}`,
  livePreviewUrl: () =>
    `${apiClient.baseUrl}/api/capture/live-preview?token=${encodeURIComponent(apiClient.getToken() || '')}`
};

/** Subscribe to /api/process/stream. Returns a disposer. */
export function openTraceStream({ afterId = 0, onEvent, onState } = {}) {
  const token = apiClient.getToken();
  if (!token) {
    onState?.('no-token');
    return () => {};
  }

  // after_id: resume from the newest event already rendered, so history is
  // not replayed as if it were live.
  const url = `${apiClient.baseUrl}/api/process/stream?after_id=${afterId}` +
    `&token=${encodeURIComponent(token)}`;
  let source;
  try {
    source = new EventSource(url);
  } catch {
    onState?.('error');
    return () => {};
  }

  source.onopen = () => onState?.('open');
  source.onerror = () => onState?.('reconnecting');
  source.onmessage = (message) => {
    if (!message.data) return;
    try {
      onEvent?.(JSON.parse(message.data));
    } catch {
      /* keep-alive comments and partial frames are ignored */
    }
  };

  return () => source.close();
}
