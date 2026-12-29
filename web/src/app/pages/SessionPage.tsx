import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router';
import { toast } from 'sonner';
import { api, clientHeaders, getToken } from '../lib/api';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';

type Entry = { name: string; size: number; mtime: number; dir: boolean };

export function SessionPage({ locale }: { locale: Locale }) {
  const { id = '' } = useParams();
  const [params] = useSearchParams();
  const kind = params.get('kind') || 'ssh';
  const name = params.get('name') || kind;
  const navigate = useNavigate();
  const termRef = useRef<HTMLDivElement>(null);
  const vncRef = useRef<HTMLDivElement>(null);
  const [path, setPath] = useState('.');
  const [entries, setEntries] = useState<Entry[]>([]);

  useEffect(() => {
    return () => {
      void api('/api/v1/sessions/' + id, { method: 'DELETE' }).catch(() => undefined);
    };
  }, [id]);

  useEffect(() => {
    if (kind !== 'ssh' || !termRef.current) return;
    const host = termRef.current;
    let ws: WebSocket | null = null;
    let term: { dispose: () => void; write: (d: string | Uint8Array) => void; onData: (cb: (d: string) => void) => void; cols: number; rows: number } | null =
      null;
    const css = document.createElement('link');
    css.rel = 'stylesheet';
    css.href = '/vendor/xterm.css';
    document.head.appendChild(css);
    const load = (src: string) =>
      new Promise<void>((resolve, reject) => {
        const s = document.createElement('script');
        s.src = src;
        s.onload = () => resolve();
        s.onerror = () => reject(new Error(src));
        document.body.appendChild(s);
      });
    void (async () => {
      try {
        await load('/vendor/xterm.js');
        await load('/vendor/xterm-addon-fit.js');
        const Terminal = (window as unknown as { Terminal: new (o: object) => typeof term }).Terminal;
        const FitAddon = (window as unknown as { FitAddon: { FitAddon: new () => { fit: () => void } } }).FitAddon;
        term = new Terminal({
          fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
          fontSize: 13,
          theme: { background: '#111111', foreground: '#e8e8e8' },
          convertEol: true,
        }) as typeof term;
        const fit = new FitAddon.FitAddon();
        (term as unknown as { loadAddon: (a: unknown) => void; open: (el: HTMLElement) => void }).loadAddon(fit);
        (term as unknown as { open: (el: HTMLElement) => void }).open(host);
        fit.fit();
        const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
        ws = new WebSocket(
          `${proto}//${location.host}/api/v1/sessions/${id}/ws?token=${encodeURIComponent(getToken())}`,
        );
        ws.binaryType = 'arraybuffer';
        ws.onmessage = (ev) => {
          if (typeof ev.data === 'string') term?.write(ev.data);
          else term?.write(new Uint8Array(ev.data as ArrayBuffer));
        };
        term?.onData((data) => ws?.readyState === 1 && ws.send(data));
      } catch (e) {
        toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
      }
    })();
    return () => {
      ws?.close();
      term?.dispose();
      css.remove();
    };
  }, [id, kind, locale]);

  useEffect(() => {
    if ((kind !== 'vnc' && kind !== 'rdp') || !vncRef.current) return;
    const host = vncRef.current;
    let rfb: { disconnect: () => void } | null = null;
    const load = new Function('u', 'return import(u)') as (u: string) => Promise<{ default: new (el: HTMLElement, url: string) => { disconnect: () => void } }>;
    void load('/novnc/core/rfb.js')
      .then((mod) => {
        const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
        const url = `${proto}//${location.host}/api/v1/sessions/${id}/ws?token=${encodeURIComponent(getToken())}`;
        rfb = new mod.default(host, url);
      })
      .catch((e) => toast.error(e instanceof Error ? e.message : t(locale, 'fail')));
    return () => rfb?.disconnect();
  }, [id, kind, locale]);

  async function loadFiles(next = path) {
    try {
      const data = await api<{ path: string; entries: Entry[] }>(
        '/api/v1/sessions/' + id + '/files?path=' + encodeURIComponent(next),
      );
      setPath(data.path);
      setEntries(data.entries || []);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  useEffect(() => {
    if (kind === 'files') void loadFiles('.');
  }, [id, kind]);

  async function downloadFile(name: string) {
    const loc = path.replace(/\/$/, '') + '/' + name;
    const resp = await fetch(
      '/api/v1/sessions/' + id + '/files?download=1&path=' + encodeURIComponent(loc),
      { headers: clientHeaders() },
    );
    if (!resp.ok) {
      toast.error(t(locale, 'fail'));
      return;
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function upload(file: File) {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = '';
    bytes.forEach((b) => {
      bin += String.fromCharCode(b);
    });
    const loc = path.replace(/\/$/, '') + '/' + file.name;
    try {
      await api('/api/v1/sessions/' + id + '/files', {
        method: 'POST',
        json: { path: loc, content: btoa(bin), encoding: 'base64' },
      });
      await loadFiles(path);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  return (
    <div className="flex min-h-dvh flex-col">
      <div className="flex items-center gap-2 border-b border-border px-3 py-2">
        <button type="button" className="btn-outline" onClick={() => navigate('/')}>
          {t(locale, 'contacts')}
        </button>
        <p className="text-sm font-medium">
          {name} · {kind}
        </p>
      </div>
      {kind === 'ssh' ? <div ref={termRef} className="min-h-0 flex-1 bg-black" /> : null}
      {kind === 'vnc' || kind === 'rdp' ? <div ref={vncRef} className="min-h-0 flex-1 bg-black" /> : null}
      {kind === 'files' ? (
        <div className="space-y-2 p-3">
          <div className="flex gap-2">
            <input className="input" value={path} onChange={(e) => setPath(e.target.value)} />
            <button type="button" className="btn-outline" onClick={() => void loadFiles(path)}>
              {t(locale, 'reload')}
            </button>
            <label className="btn-primary cursor-pointer">
              {t(locale, 'upload')}
              <input
                type="file"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) void upload(file);
                }}
              />
            </label>
          </div>
          <ul className="divide-y divide-border rounded-xl border border-border">
            {path !== '.' && path !== '/' ? (
              <li>
                <button
                  type="button"
                  className="block w-full px-3 py-1.5 text-left text-xs"
                  onClick={() => void loadFiles(path.replace(/\/[^/]+\/?$/, '') || '.')}
                >
                  ..
                </button>
              </li>
            ) : null}
            {entries.map((row) => (
              <li key={row.name} className="flex items-center justify-between px-3 py-1.5 text-xs">
                <button
                  type="button"
                  className="text-left"
                  onClick={() => {
                    if (row.dir) void loadFiles((path === '.' ? '' : path.replace(/\/$/, '') + '/') + row.name);
                    else void downloadFile(row.name);
                  }}
                >
                  {row.dir ? row.name + '/' : row.name}
                </button>
                <span className="text-muted-foreground">{row.dir ? '' : row.size}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
