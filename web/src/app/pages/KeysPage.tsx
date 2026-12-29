import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { api, type ApiKey } from '../lib/api';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';

export function KeysPage({ locale }: { locale: Locale }) {
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [name, setName] = useState('desktop');
  const [fresh, setFresh] = useState('');

  async function load() {
    const data = await api<{ keys: ApiKey[] }>('/api/v1/keys');
    setKeys(data.keys);
  }

  useEffect(() => {
    void load().catch((e) => toast.error(e instanceof Error ? e.message : t(locale, 'fail')));
  }, [locale]);

  async function create() {
    try {
      const created = await api<ApiKey>('/api/v1/keys', { method: 'POST', json: { name } });
      setFresh(created.key || '');
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  async function remove(id: string) {
    if (!confirm(t(locale, 'confirmDeleteKey'))) return;
    try {
      await api('/api/v1/keys/' + id, { method: 'DELETE' });
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  return (
    <div className="mx-auto max-w-2xl space-y-4 p-6">
      <h1 className="text-brand">{t(locale, 'keys')}</h1>
      <div className="flex gap-2">
        <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder={t(locale, 'keyName')} />
        <button type="button" className="btn-primary shrink-0" onClick={() => void create()}>
          {t(locale, 'createKey')}
        </button>
      </div>
      {fresh ? (
        <div className="rounded-xl border border-border bg-card p-3">
          <p className="mb-2 text-size-meta text-muted-foreground">{t(locale, 'keyOnce')}</p>
          <code className="block break-all text-xs">{fresh}</code>
          <button
            type="button"
            className="btn-outline mt-2"
            onClick={() => {
              void navigator.clipboard.writeText(fresh);
              toast.success(t(locale, 'copied'));
            }}
          >
            {t(locale, 'copy')}
          </button>
        </div>
      ) : null}
      {keys.length === 0 ? <p className="text-size-meta text-muted-foreground">{t(locale, 'noKeys')}</p> : null}
      <ul className="space-y-2">
        {keys.map((k) => (
          <li key={k.id} className="flex items-center gap-2 rounded-xl border border-border bg-card px-3 py-2">
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium">{k.name}</p>
              <p className="text-size-caption text-muted-foreground">{new Date(k.created * 1000).toLocaleString()}</p>
            </div>
            <button type="button" className="btn-outline" onClick={() => void remove(k.id)}>
              {t(locale, 'delete')}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
