import { useEffect, useState } from 'react';
import { Navigate, Route, Routes } from 'react-router';
import { api, getToken, setToken, watchGps, type User } from './lib/api';
import { applyTheme, DEFAULT_THEME } from './lib/themes';
import { normalizeLocale, type Locale } from './lib/i18n';
import { LoginPage } from './pages/LoginPage';
import { ContactsPage } from './pages/ContactsPage';
import { KeysPage } from './pages/KeysPage';
import { UsersPage } from './pages/UsersPage';
import { HistoryPage } from './pages/HistoryPage';
import { SshKeysPage } from './pages/SshKeysPage';
import { SessionPage } from './pages/SessionPage';
import { AppShell } from './layout/AppShell';

const LOCALE_KEY = 'vmc_locale';
const THEME_KEY = 'vmc_theme';

export function App() {
  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const [locale, setLocale] = useState<Locale>(() => normalizeLocale(localStorage.getItem(LOCALE_KEY)));
  const [themeId, setThemeId] = useState(() => localStorage.getItem(THEME_KEY) || DEFAULT_THEME);

  useEffect(() => {
    applyTheme(themeId);
  }, [themeId]);

  useEffect(() => {
    watchGps();
    const token = getToken();
    if (!token) {
      setBooting(false);
      return;
    }
    void api<{ user: User }>('/api/v1/me')
      .then((data) => setUser(data.user))
      .catch(() => setToken(null))
      .finally(() => setBooting(false));
  }, []);

  function persistLocale(next: Locale) {
    setLocale(next);
    localStorage.setItem(LOCALE_KEY, next);
  }

  function persistTheme(next: string) {
    setThemeId(next);
    applyTheme(next);
    localStorage.setItem(THEME_KEY, next);
  }

  async function logout() {
    try {
      await api('/api/v1/logout', { method: 'POST', json: {} });
    } catch {
      /* ignore */
    }
    setToken(null);
    setUser(null);
  }

  if (booting) return <div className="p-6 text-sm text-muted-foreground">…</div>;
  if (!user) {
    return (
      <LoginPage
        onAuthed={setUser}
        locale={locale}
        themeId={themeId}
        onLocale={persistLocale}
        onTheme={persistTheme}
      />
    );
  }

  return (
    <Routes>
      <Route
        element={
          <AppShell
            user={user}
            locale={locale}
            themeId={themeId}
            onLocale={persistLocale}
            onTheme={persistTheme}
            onLogout={() => void logout()}
          />
        }
      >
        <Route index element={<ContactsPage locale={locale} />} />
        <Route path="keys" element={<KeysPage locale={locale} />} />
        <Route path="ssh-keys" element={<SshKeysPage locale={locale} />} />
        <Route path="history" element={<HistoryPage locale={locale} />} />
        <Route path="session/:id" element={<SessionPage locale={locale} />} />
        <Route path="users" element={user.role === 'admin' ? <UsersPage locale={locale} /> : <Navigate to="/" />} />
        <Route path="*" element={<Navigate to="/" />} />
      </Route>
    </Routes>
  );
}
