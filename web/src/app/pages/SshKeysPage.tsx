import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { api, download, type SshKey } from '../lib/api';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';

export function SshKeysPage({ locale }: { locale: Locale }) {
  const [keys, setKeys] = useState<SshKey[]>([]);
  const [name, setName] = useState('id_ed25519');
  const [pub, setPub] = useState('');
  const [priv, setPriv] = useState('');

  async function load() {
    const data = await api<{ keys: SshKey[] }>('/api/v1/ssh-keys');
    setKeys(data.keys);
  }

  useEffect(() => {
    void load().catch((e) => toast.error(e instanceof Error ? e.message : t(locale, 'fail')));
  }, [locale]);

  async function save() {
    try {
      await api('/api/v1/ssh-keys', { method: 'POST', json: { name, public: pub, private: priv } });
      setPub('');
      setPriv('');
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t(locale, 'fail'));
    }
  }

  async function readFile(file: File, which: 'public' | 'private') {
    const text = await file.text();
    if (which === 'public') setPub(text);
    else setPriv(text);
    if (!name || name === 'id_ed25519') setName(file.name.replace(/\.pub$/, ''));
  }

  return (
    <div className="mx-auto max-w-2xl space-y-4 p-6">
      <h1 className="text-brand">{t(locale, 'sshKeys')}</h1>
      <p className="text-size-meta text-muted-foreground">{t(locale, 'sshKeysHint')}</p>
      <label className="block space-y-1">
        <span className="text-size-meta text-muted-foreground">{t(locale, 'keyName')}</span>
        <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="block space-y-1">
        <span className="text-size-meta text-muted-foreground">{t(locale, 'publicKey')}</span>
        <textarea className="input min-h-20" value={pub} onChange={(e) => setPub(e.target.value)} />
        <input type="file" onChange={(e) => e.target.files?.[0] && void readFile(e.target.files[0], 'public')} />
      </label>
      <label className="block space-y-1">
        <span className="text-size-meta text-muted-foreground">{t(locale, 'privateKey')}</span>
        <textarea className="input min-h-20" value={priv} onChange={(e) => setPriv(e.target.value)} />
        <input type="file" onChange={(e) => e.target.files?.[0] && void readFile(e.target.files[0], 'private')} />
      </label>
      <button type="button" className="btn-primary" onClick={() => void save()}>
        {t(locale, 'upload')}
      </button>
      <ul className="space-y-2">
        {keys.map((k) => (
          <li key={k.name} className="rounded-xl border border-border bg-card px-3 py-2">
            <div className="flex items-center gap-2">
              <p className="min-w-0 flex-1 truncate text-sm font-medium">{k.name}</p>
              <button
                type="button"
                className="btn-outline"
                onClick={() => void download('/api/v1/ssh-keys/' + k.name, k.name + '.pub')}
              >
                {t(locale, 'publicKey')}
              </button>
              {k.has_private ? (
                <button
                  type="button"
                  className="btn-outline"
                  onClick={() => void download('/api/v1/ssh-keys/' + k.name + '/private', k.name)}
                >
                  {t(locale, 'privateKey')}
                </button>
              ) : null}
              <button
                type="button"
                className="btn-outline"
                onClick={() =>
                  void api('/api/v1/ssh-keys/' + k.name, { method: 'DELETE' })
                    .then(load)
                    .catch((e) => toast.error(e instanceof Error ? e.message : t(locale, 'fail')))
                }
              >
                {t(locale, 'delete')}
              </button>
            </div>
            <pre className="mt-2 overflow-auto text-[10px] text-muted-foreground">{k.public}</pre>
          </li>
        ))}
      </ul>
    </div>
  );
}
