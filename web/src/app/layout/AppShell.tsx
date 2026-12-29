import { NavLink, Outlet } from 'react-router';
import { BookUser, History, KeyRound, LogOut, Users, KeySquare } from 'lucide-react';
import { ThemeLocaleSwitchers } from '../components/ThemeLocaleSwitchers';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';
import { cn } from '../lib/cn';
import type { User } from '../lib/api';

export function AppShell({
  user,
  locale,
  themeId,
  onLocale,
  onTheme,
  onLogout,
}: {
  user: User;
  locale: Locale;
  themeId: string;
  onLocale: (l: Locale) => void;
  onTheme: (id: string) => void;
  onLogout: () => void;
}) {
  const nav = [
    { to: '/', icon: BookUser, key: 'contacts' as const, end: true },
    { to: '/keys', icon: KeyRound, key: 'keys' as const, end: false },
    { to: '/ssh-keys', icon: KeySquare, key: 'sshKeys' as const, end: false },
    { to: '/history', icon: History, key: 'history' as const, end: false },
    ...(user.role === 'admin' ? [{ to: '/users', icon: Users, key: 'users' as const, end: false }] : []),
  ];

  return (
    <div className="flex min-h-dvh bg-surface-page app-shell">
      <aside className="flex w-52 shrink-0 flex-col border-r border-border bg-card p-3">
        <div className="mb-4 px-1.5">
          <p className="text-xs font-bold tracking-tight">{t(locale, 'brand')}</p>
          <p className="truncate text-[10px] text-muted-foreground">@{user.username}</p>
        </div>
        <nav className="flex flex-1 flex-col gap-0.5">
          {nav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                cn(
                  'flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs font-medium transition',
                  isActive
                    ? 'bg-primary text-primary-foreground shadow-sm'
                    : 'text-muted-foreground hover:bg-muted hover:text-foreground',
                )
              }
            >
              <item.icon className="h-3.5 w-3.5 shrink-0" />
              {t(locale, item.key)}
            </NavLink>
          ))}
        </nav>
        <div className="flex items-center justify-end px-1">
          <ThemeLocaleSwitchers locale={locale} themeId={themeId} onLocale={onLocale} onTheme={onTheme} />
        </div>
        <div className="mt-2 flex items-center gap-1.5 border-t border-border pt-2">
          <p className="min-w-0 flex-1 truncate text-xs font-medium">{user.username}</p>
          <button
            type="button"
            title={t(locale, 'logout')}
            aria-label={t(locale, 'logout')}
            onClick={onLogout}
            className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted"
          >
            <LogOut className="h-3.5 w-3.5" />
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-auto">
        <Outlet />
      </main>
    </div>
  );
}
