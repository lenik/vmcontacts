import { useState } from 'react';
import { toast } from 'sonner';
import { api, setToken, type User } from '../lib/api';
import { ThemeLocaleSwitchers } from '../components/ThemeLocaleSwitchers';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';

export function LoginPage({
  onAuthed,
  locale,
  themeId,
  onLocale,
  onTheme,
}: {
  onAuthed: (user: User) => void;
  locale: Locale;
  themeId: string;
  onLocale: (l: Locale) => void;
  onTheme: (id: string) => void;
}) {
  const [username, setUsername] = useState('bot');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const data = await api<{ token: string; user: User }>('/api/v1/login', {
        method: 'POST',
        json: { username, password },
      });
      setToken(data.token);
      onAuthed(data.user);
      toast.success(t(locale, 'welcomeBack'));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t(locale, 'fail'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="relative flex min-h-dvh items-center justify-center overflow-hidden px-4">
      <div
        className="pointer-events-none absolute inset-0 opacity-80"
        style={{
          background:
            'radial-gradient(ellipse 80% 60% at 20% 10%, color-mix(in oklab, var(--primary) 22%, transparent), transparent 60%), radial-gradient(ellipse 70% 50% at 90% 80%, color-mix(in oklab, var(--accent) 60%, transparent), transparent 55%)',
        }}
      />
      <div className="absolute right-4 top-4 z-10">
        <ThemeLocaleSwitchers locale={locale} themeId={themeId} onLocale={onLocale} onTheme={onTheme} />
      </div>
      <form
        onSubmit={submit}
        className="relative w-full max-w-sm space-y-5 rounded-xl border border-border bg-card/95 p-6 shadow-lg backdrop-blur"
      >
        <div className="flex flex-col items-center gap-2 text-center">
          <p className="text-brand">{t(locale, 'brand')}</p>
          <p className="text-size-meta text-muted-foreground">{t(locale, 'tagline')}</p>
        </div>
        <label className="block space-y-1">
          <span className="text-size-meta text-muted-foreground">{t(locale, 'username')}</span>
          <input
            required
            className="input"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
          />
        </label>
        <label className="block space-y-1">
          <span className="text-size-meta text-muted-foreground">{t(locale, 'password')}</span>
          <div className="flex gap-1">
            <input
              required
              type={showPassword ? 'text' : 'password'}
              className="input"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
            />
            <button
              type="button"
              className="btn-outline shrink-0"
              title={showPassword ? t(locale, 'hidePassword') : t(locale, 'showPassword')}
              onClick={() => setShowPassword((v) => !v)}
            >
              {showPassword ? t(locale, 'hidePassword') : t(locale, 'showPassword')}
            </button>
          </div>
        </label>
        <button type="submit" disabled={busy} className="btn-primary w-full">
          {busy ? t(locale, 'pleaseWait') : t(locale, 'login')}
        </button>
        <p className="text-center text-size-caption text-muted-foreground">{t(locale, 'defaultAdmin')}</p>
      </form>
    </div>
  );
}
