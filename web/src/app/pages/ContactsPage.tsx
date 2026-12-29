import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import { toast } from 'sonner';
import { LayoutGrid, List, AppWindow, Eye, EyeOff } from 'lucide-react';
import { api, type HistoryRow } from '../lib/api';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';
import { cn } from '../lib/cn';

type Group = { id: string; name: string; parent?: string };
type Endpoint = {
  protocol?: string;
  host?: string;
  port?: number;
  user?: string;
  credential?: string;
  label?: string;
};
type Contact = {
  id: string;
  name: string;
  description?: string;
  os?: string;
  group?: string;
  tags?: string[];
  template?: boolean;
  endpoints?: Endpoint[];
  metadata?: Record<string, string>;
  provider?: string;
  public_ip?: string;
  geo?: Record<string, string>;
  state?: string;
  last_used?: number;
  favorite?: boolean;
};
type Library = { groups: Group[]; contacts: Contact[] };
type ViewMode = 'card' | 'icon' | 'list';

const VIEW_KEY = 'vmc_view';

function propertyRows(
  draft: Contact,
  library: Library,
  locale: Locale,
  meta: Record<string, string>,
): [string, string][] {
  const ip = [meta.public_ips, draft.public_ip, meta.public_ip]
    .filter(Boolean)
    .join(',')
    .split(/[,;\s]+/)
    .map((s) => s.trim())
    .filter((s, i, all) => s && all.indexOf(s) === i)
    .join(', ');
  const rows: [string, string][] = [
    [t(locale, 'os'), draft.os || ''],
    [t(locale, 'group'), groupPath(library.groups, draft.group || '')],
    [t(locale, 'provider'), draft.provider || ''],
    [t(locale, 'publicIp'), ip],
    [t(locale, 'region'), [draft.geo?.country, draft.geo?.region, draft.geo?.city].filter(Boolean).join(', ')],
  ];
  if (draft.last_used) {
    rows.push([t(locale, 'lastUsed'), new Date(draft.last_used * 1000).toLocaleString()]);
  }
  for (const ep of draft.endpoints || []) {
    const label = ep.label || ep.protocol || t(locale, 'protocol');
    const user = ep.user ? `${ep.user}@` : '';
    const port = ep.port ? `:${ep.port}` : '';
    rows.push([label, `${ep.protocol || 'ssh'}://${user}${ep.host || ''}${port}`]);
  }
  for (const [k, v] of Object.entries(meta)) {
    if ((k === 'public_ip' || k === 'public_ips') && ip.includes(String(v).split(',')[0])) continue;
    rows.push([k, String(v)]);
  }
  return rows;
}

function groupPath(groups: Group[], id: string) {
  const map = Object.fromEntries(groups.map((g) => [g.id, g]));
  const names: string[] = [];
  const seen = new Set<string>();
  while (id && map[id] && !seen.has(id)) {
    seen.add(id);
    names.push(map[id].name);
    id = map[id].parent || '';
  }
  return names.reverse().join('/');
}

function descendants(groups: Group[], id: string) {
  const out = new Set<string>();
  const walk = (p: string) => {
    for (const g of groups) {
      if (g.parent === p && !out.has(g.id)) {
        out.add(g.id);
        walk(g.id);
      }
    }
  };
  walk(id);
  return out;
}

function OsIcon({ os, name, size = 28, state }: { os?: string; name?: string; size?: number; state?: string }) {
  const guess = (os || '').trim() || 'other';
  const [src, setSrc] = useState(`/os/${guess}.svg`);
  useEffect(() => {
    setSrc(`/os/${(os || '').trim() || 'other'}.svg`);
  }, [os, name]);
  return (
    <img
      src={src}
      alt={os || name || ''}
      width={size}
      height={size}
      className={cn(
        'shrink-0 rounded-md',
        state === 'stopped' && 'grayscale',
        state === 'offline' && 'opacity-45',
      )}
      onError={() => {
        if (!src.endsWith('/other.svg')) setSrc('/os/other.svg');
      }}
    />
  );
}

export function ContactsPage({ locale }: { locale: Locale }) {
  const navigate = useNavigate();
  const [rev, setRev] = useState(0);
  const [library, setLibrary] = useState<Library>({ groups: [], contacts: [] });
  const [group, setGroup] = useState('');
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState('');
  const [draft, setDraft] = useState<Contact | null>(null);
  const [view, setView] = useState<ViewMode>(() => (localStorage.getItem(VIEW_KEY) as ViewMode) || 'card');
  const [showSecret, setShowSecret] = useState(false);
  const [history, setHistory] = useState<HistoryRow[]>([]);

  async function load() {
    const snap = await api<{ rev: number; library: Library }>('/api/v1/library');
    setRev(snap.rev);
    setLibrary({ groups: snap.library.groups || [], contacts: snap.library.contacts || [] });
  }

  useEffect(() => {
    void load().catch((e) => toast.error(e instanceof Error ? e.message : t(locale, 'fail')));
  }, [locale]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    let rows = library.contacts.filter((c) => (group === 'tmpl' ? Boolean(c.template) : !c.template));
    if (group && group !== 'tmpl') {
      const ids = descendants(library.groups, group);
      ids.add(group);
      rows = rows.filter((c) => ids.has(c.group || ''));
    }
    if (q) {
      rows = rows.filter((c) => {
        const ep = (c.endpoints || [])[0] || {};
        return [c.name, c.description, c.os, (c.tags || []).join(' '), ep.host, ep.user, c.public_ip]
          .join(' ')
          .toLowerCase()
          .includes(q);
      });
    }
    return rows.sort((a, b) => a.name.localeCompare(b.name));
  }, [library, group, query]);

  function persistView(next: ViewMode) {
    setView(next);
    localStorage.setItem(VIEW_KEY, next);
  }

  function open(contact: Contact | null) {
    setShowSecret(false);
    if (!contact) {
      setSelected('new');
      setHistory([]);
      setDraft({
        id: '',
        name: '',
        description: '',
        os: 'linux',
        group,
        tags: [],
        metadata: {},
        endpoints: [{ protocol: 'ssh', host: '', port: 0, user: '', credential: '' }],
      });
      return;
    }
    setSelected(contact.id);
    setDraft({
      ...contact,
      metadata: { ...(contact.metadata || {}) },
      endpoints: (contact.endpoints || []).map((e) => ({ ...e })),
    });
    void api<{ history: HistoryRow[] }>('/api/v1/history?contact=' + encodeURIComponent(contact.id))
      .then((data) => setHistory(data.history || []))
      .catch(() => setHistory([]));
  }

  async function save() {
    if (!draft) return;
    try {
      const saved = draft.id
        ? await api<Contact>('/api/v1/contacts/' + draft.id, { method: 'PUT', json: draft })
        : await api<Contact>('/api/v1/contacts', { method: 'POST', json: draft });
      setSelected(saved.id);
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  async function remove() {
    if (!draft?.id || !confirm(t(locale, 'confirmDelete'))) return;
    try {
      await api('/api/v1/contacts/' + draft.id, { method: 'DELETE' });
      setSelected('');
      setDraft(null);
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  async function connect(kind: string) {
    if (!draft?.id) return;
    try {
      const sess = await api<{ id: string }>('/api/v1/sessions', {
        method: 'POST',
        json: { contact: draft.id, kind },
      });
      navigate(`/session/${sess.id}?kind=${encodeURIComponent(kind)}&name=${encodeURIComponent(draft.name)}`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  const ep = draft?.endpoints?.[0] || { protocol: 'ssh', host: '', port: 0, user: '', credential: '' };
  const meta = draft?.metadata || {};

  return (
    <div className="grid min-h-dvh grid-cols-[200px_1fr_360px]">
      <aside className="border-r border-border p-3 panel-scroll">
        <div className="mb-2 flex items-center justify-between">
          <p className="text-section-label">{t(locale, 'group')}</p>
          <button type="button" className="btn-ghost" onClick={() => void load()}>
            {t(locale, 'reload')}
          </button>
        </div>
        <button
          type="button"
          className={cn('mb-1 block w-full rounded-lg px-2 py-1 text-left text-xs', !group && 'bg-muted font-medium')}
          onClick={() => setGroup('')}
        >
          {t(locale, 'allContacts')}
        </button>
        <button
          type="button"
          className={cn('mb-1 block w-full rounded-lg px-2 py-1 text-left text-xs', group === 'tmpl' && 'bg-muted font-medium')}
          onClick={() => setGroup('tmpl')}
        >
          {t(locale, 'templates')}
        </button>
        {[...library.groups]
          .sort((a, b) => groupPath(library.groups, a.id).localeCompare(groupPath(library.groups, b.id)))
          .map((g) => (
            <button
              key={g.id}
              type="button"
              className={cn(
                'mb-1 block w-full rounded-lg px-2 py-1 text-left text-xs',
                group === g.id && 'bg-muted font-medium',
              )}
              onClick={() => setGroup(g.id)}
            >
              {groupPath(library.groups, g.id)}
            </button>
          ))}
      </aside>
      <section className="p-3 panel-scroll">
        <div className="mb-3 flex gap-2">
          <input
            className="input"
            placeholder={t(locale, 'search')}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <div className="flex shrink-0 rounded-lg border border-border">
            {(
              [
                ['card', LayoutGrid, 'viewCard'],
                ['icon', AppWindow, 'viewIcon'],
                ['list', List, 'viewList'],
              ] as const
            ).map(([id, Icon, label]) => (
              <button
                key={id}
                type="button"
                title={t(locale, label)}
                className={cn('px-2 py-1.5', view === id && 'bg-muted')}
                onClick={() => persistView(id)}
              >
                <Icon className="h-3.5 w-3.5" />
              </button>
            ))}
          </div>
          <button type="button" className="btn-primary shrink-0" onClick={() => open(null)}>
            {t(locale, 'newContact')}
          </button>
        </div>
        <p className="mb-2 text-size-caption text-muted-foreground">
          {t(locale, 'contactsCount').replace('{n}', String(visible.length)).replace('{rev}', String(rev))}
        </p>
        {view === 'list' ? (
          <table className="w-full text-left text-xs">
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1">{t(locale, 'name')}</th>
                <th>{t(locale, 'os')}</th>
                <th>{t(locale, 'host')}</th>
                <th>{t(locale, 'group')}</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((c) => {
                const first = (c.endpoints || [])[0] || {};
                return (
                  <tr
                    key={c.id}
                    className={cn('cursor-pointer border-t border-border', selected === c.id && 'bg-muted')}
                    onClick={() => open(c)}
                  >
                    <td className="py-1.5">
                      <span className="inline-flex items-center gap-2">
                        <OsIcon os={c.os} name={c.name} size={18} state={c.state} />
                        {c.name}
                      </span>
                    </td>
                    <td>{c.os}</td>
                    <td>{first.host}</td>
                    <td>{groupPath(library.groups, c.group || '') || t(locale, 'ungrouped')}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : view === 'icon' ? (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(88px,1fr))] gap-2">
            {visible.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => open(c)}
                className={cn(
                  'flex flex-col items-center gap-1 rounded-xl border border-border bg-card p-2',
                  selected === c.id && 'border-primary',
                )}
              >
                <OsIcon os={c.os} name={c.name} size={40} state={c.state} />
                <span className="line-clamp-2 text-center text-[11px]">{c.name}</span>
              </button>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-2">
            {visible.map((c) => {
              const first = (c.endpoints || [])[0] || {};
              return (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => open(c)}
                  className={cn(
                    'rounded-xl border border-border bg-card px-3 py-2 text-left',
                    selected === c.id && 'border-primary',
                  )}
                >
                  <div className="flex items-start gap-2">
                    <OsIcon os={c.os} name={c.name} size={32} state={c.state} />
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{c.name}</p>
                      <p className="text-size-caption text-muted-foreground">
                        {c.os || 'linux'}
                        {c.state ? ` · ${c.state}` : ''}
                      </p>
                    </div>
                  </div>
                  <p className="mt-2 text-size-caption text-muted-foreground">
                    {groupPath(library.groups, c.group || '') || t(locale, 'ungrouped')}
                    {first.protocol
                      ? ` · ${first.protocol}://${first.user || ''}${first.user ? '@' : ''}${first.host || ''}`
                      : ''}
                  </p>
                  {c.description ? <p className="mt-1 line-clamp-2 text-size-caption">{c.description}</p> : null}
                </button>
              );
            })}
          </div>
        )}
      </section>
      <section className="border-l border-border p-3 panel-scroll">
        {draft ? (
          <div className="space-y-2">
            <div className="mb-2 flex items-center gap-2">
              <OsIcon os={draft.os} name={draft.name} size={36} state={draft.state} />
              <div>
                <p className="text-sm font-medium">{draft.name || t(locale, 'newContact')}</p>
                <p className="text-size-caption text-muted-foreground">{draft.os}</p>
              </div>
            </div>
            {(
              [
                ['name', 'name'],
                ['description', 'description'],
                ['os', 'os'],
              ] as const
            ).map(([field, label]) => (
              <label key={field} className="block space-y-1">
                <span className="text-size-meta text-muted-foreground">{t(locale, label)}</span>
                <input
                  className="input"
                  value={String(draft[field] || '')}
                  onChange={(e) => setDraft({ ...draft, [field]: e.target.value })}
                />
              </label>
            ))}
            <label className="block space-y-1">
              <span className="text-size-meta text-muted-foreground">{t(locale, 'group')}</span>
              <select
                className="input"
                value={draft.group || ''}
                onChange={(e) => setDraft({ ...draft, group: e.target.value })}
              >
                <option value="">{t(locale, 'ungrouped')}</option>
                {library.groups.map((g) => (
                  <option key={g.id} value={g.id}>
                    {groupPath(library.groups, g.id)}
                  </option>
                ))}
              </select>
            </label>
            {(['protocol', 'host', 'user'] as const).map((field) => (
              <label key={field} className="block space-y-1">
                <span className="text-size-meta text-muted-foreground">{t(locale, field)}</span>
                <input
                  className="input"
                  value={String(ep[field] || '')}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      endpoints: [{ ...ep, [field]: e.target.value }, ...(draft.endpoints || []).slice(1)],
                    })
                  }
                />
              </label>
            ))}
            <label className="block space-y-1">
              <span className="text-size-meta text-muted-foreground">{t(locale, 'port')}</span>
              <input
                className="input"
                type="number"
                value={ep.port || 0}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    endpoints: [{ ...ep, port: Number(e.target.value || 0) }, ...(draft.endpoints || []).slice(1)],
                  })
                }
              />
            </label>
            <label className="block space-y-1">
              <span className="text-size-meta text-muted-foreground">{t(locale, 'password')}</span>
              <div className="flex gap-1">
                <input
                  className="input"
                  type={showSecret ? 'text' : 'password'}
                  value={ep.credential || ''}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      endpoints: [{ ...ep, credential: e.target.value }, ...(draft.endpoints || []).slice(1)],
                    })
                  }
                />
                <button
                  type="button"
                  className="btn-outline shrink-0"
                  title={showSecret ? t(locale, 'hidePassword') : t(locale, 'showPassword')}
                  onClick={() => setShowSecret((v) => !v)}
                >
                  {showSecret ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                </button>
              </div>
            </label>
            <label className="block space-y-1">
              <span className="text-size-meta text-muted-foreground">{t(locale, 'tags')}</span>
              <input
                className="input"
                value={(draft.tags || []).join(', ')}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    tags: e.target.value.split(',').map((s) => s.trim()).filter(Boolean),
                  })
                }
              />
            </label>
            <div className="overflow-auto rounded-xl border border-border">
              <p className="border-b border-border px-2 py-1 text-size-meta text-muted-foreground">
                {t(locale, 'details')}
              </p>
              <table className="w-full text-left text-xs">
                <thead className="bg-muted text-muted-foreground">
                  <tr>
                    <th className="px-2 py-1.5 font-medium">{t(locale, 'property')}</th>
                    <th className="px-2 py-1.5 font-medium">{t(locale, 'value')}</th>
                  </tr>
                </thead>
                <tbody>
                  {propertyRows(draft, library, locale, meta).map(([label, value], i) => (
                    <tr key={`${i}-${label}`} className="border-t border-border">
                      <td className="w-[42%] px-2 py-1.5 text-muted-foreground">{label}</td>
                      <td className="px-2 py-1.5 break-all">{value || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {draft.id ? (
              <div className="flex flex-wrap gap-1">
                <button type="button" className="btn-outline" onClick={() => void connect('ssh')}>
                  {t(locale, 'terminal')}
                </button>
                <button type="button" className="btn-outline" onClick={() => void connect('vnc')}>
                  {t(locale, 'vnc')}
                </button>
                <button type="button" className="btn-outline" onClick={() => void connect('rdp')}>
                  {t(locale, 'rdp')}
                </button>
                <button type="button" className="btn-outline" onClick={() => void connect('files')}>
                  {t(locale, 'files')}
                </button>
              </div>
            ) : null}
            <div className="flex gap-2 pt-2">
              <button type="button" className="btn-primary" onClick={() => void save()}>
                {t(locale, 'save')}
              </button>
              {draft.id ? (
                <button type="button" className="btn-outline" onClick={() => void remove()}>
                  {t(locale, 'delete')}
                </button>
              ) : null}
            </div>
            {history.length ? (
              <div className="pt-2">
                <p className="mb-1 text-size-meta text-muted-foreground">{t(locale, 'history')}</p>
                <ul className="space-y-1">
                  {history.slice(0, 12).map((row) => (
                    <li key={row.id} className="rounded-lg bg-muted px-2 py-1 text-[11px]">
                      <span className="font-medium">{row.kind}</span>
                      {' · '}
                      {new Date(row.at * 1000).toLocaleString()}
                      {row.app ? ` · ${row.app}` : ''}
                      {row.version ? ` ${row.version}` : ''}
                      {row.client_ip ? ` · ${row.client_ip}` : ''}
                      {row.gps ? ` · ${row.gps}` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        ) : (
          <p className="text-size-meta text-muted-foreground">{t(locale, 'contacts')}</p>
        )}
      </section>
    </div>
  );
}
