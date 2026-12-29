const TOKEN_KEY = 'vmc_token';
const GPS_KEY = 'vmc_gps';

export type User = {
  id: string;
  username: string;
  role: 'admin' | 'user';
  created: number;
};

export type ApiKey = { id: string; name: string; created: number; key?: string };

export type HistoryRow = {
  id: string;
  kind: string;
  contact_id: string;
  at: number;
  client_ip: string;
  gps: string;
  app: string;
  version: string;
  user_agent: string;
  extra?: Record<string, unknown>;
};

export type SshKey = {
  name: string;
  public: string;
  has_private: boolean;
  updated: number;
};

export function getToken(): string {
  return sessionStorage.getItem(TOKEN_KEY) || '';
}

export function setToken(token: string | null) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

export function setGps(value: string) {
  if (value) sessionStorage.setItem(GPS_KEY, value);
  else sessionStorage.removeItem(GPS_KEY);
}

export function clientHeaders(): Record<string, string> {
  const headers: Record<string, string> = {
    'X-VMC-App': 'vmcontacts-web',
    'X-VMC-Version': '0.1.0',
  };
  const gps = sessionStorage.getItem(GPS_KEY);
  if (gps) headers['X-VMC-GPS'] = gps;
  const token = getToken();
  if (token) headers.Authorization = 'Bearer ' + token;
  return headers;
}

export async function api<T>(path: string, opts: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers = new Headers(opts.headers);
  for (const [k, v] of Object.entries(clientHeaders())) headers.set(k, v);
  if (opts.json !== undefined) headers.set('Content-Type', 'application/json');
  const resp = await fetch(path, {
    ...opts,
    headers,
    body: opts.json !== undefined ? JSON.stringify(opts.json) : opts.body,
  });
  const ctype = resp.headers.get('Content-Type') || '';
  if (ctype.includes('application/json')) {
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error((body as { error?: string }).error || 'HTTP ' + resp.status);
    return body as T;
  }
  if (!resp.ok) throw new Error('HTTP ' + resp.status);
  return (await resp.blob()) as T;
}

export async function download(path: string, filename: string) {
  const resp = await fetch(path, { headers: clientHeaders() });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error((body as { error?: string }).error || 'HTTP ' + resp.status);
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function watchGps() {
  if (!navigator.geolocation) return;
  navigator.geolocation.getCurrentPosition(
    (pos) => setGps(`${pos.coords.latitude.toFixed(5)},${pos.coords.longitude.toFixed(5)}`),
    () => undefined,
    { maximumAge: 300000, timeout: 8000 },
  );
}
