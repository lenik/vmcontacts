import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { api, type User } from '../lib/api';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';

export function UsersPage({ locale }: { locale: Locale }) {
  const [users, setUsers] = useState<User[]>([]);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState<'user' | 'admin'>('user');

  async function load() {
    const data = await api<{ users: User[] }>('/api/v1/users');
    setUsers(data.users);
  }

  useEffect(() => {
    void load().catch((e) => toast.error(e instanceof Error ? e.message : t(locale, 'fail')));
  }, [locale]);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    try {
      await api('/api/v1/users', { method: 'POST', json: { username, password, role } });
      setUsername('');
      setPassword('');
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t(locale, 'fail'));
    }
  }

  async function reset(id: string) {
    const next = prompt(t(locale, 'newPassword'));
    if (!next) return;
    try {
      await api('/api/v1/users/' + id, { method: 'PATCH', json: { password: next } });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t(locale, 'fail'));
    }
  }

  async function remove(id: string) {
    if (!confirm(t(locale, 'confirmDeleteUser'))) return;
    try {
      await api('/api/v1/users/' + id, { method: 'DELETE' });
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t(locale, 'fail'));
    }
  }

  return (
    <div className="mx-auto max-w-2xl space-y-4 p-6">
      <h1 className="text-brand">{t(locale, 'users')}</h1>
      <form onSubmit={create} className="grid gap-2 rounded-xl border border-border bg-card p-3 sm:grid-cols-4">
        <input className="input" placeholder={t(locale, 'username')} value={username} onChange={(e) => setUsername(e.target.value)} required />
        <input className="input" type="password" placeholder={t(locale, 'password')} value={password} onChange={(e) => setPassword(e.target.value)} required />
        <select className="input" value={role} onChange={(e) => setRole(e.target.value as 'user' | 'admin')}>
          <option value="user">{t(locale, 'member')}</option>
          <option value="admin">{t(locale, 'admin')}</option>
        </select>
        <button type="submit" className="btn-primary">
          {t(locale, 'addUser')}
        </button>
      </form>
      <ul className="space-y-2">
        {users.map((u) => (
          <li key={u.id} className="flex items-center gap-2 rounded-xl border border-border bg-card px-3 py-2">
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium">{u.username}</p>
              <p className="text-size-caption text-muted-foreground">{u.role}</p>
            </div>
            <button type="button" className="btn-outline" onClick={() => void reset(u.id)}>
              {t(locale, 'newPassword')}
            </button>
            <button type="button" className="btn-outline" onClick={() => void remove(u.id)}>
              {t(locale, 'delete')}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
