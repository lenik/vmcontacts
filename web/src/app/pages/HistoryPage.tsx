import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { api, type HistoryRow } from '../lib/api';
import type { Locale } from '../lib/i18n';
import { t } from '../lib/i18n';

export function HistoryPage({ locale }: { locale: Locale }) {
  const [rows, setRows] = useState<HistoryRow[]>([]);

  useEffect(() => {
    void api<{ history: HistoryRow[] }>('/api/v1/history')
      .then((data) => setRows(data.history || []))
      .catch((e) => toast.error(e instanceof Error ? e.message : t(locale, 'fail')));
  }, [locale]);

  return (
    <div className="space-y-3 p-6">
      <h1 className="text-brand">{t(locale, 'history')}</h1>
      <p className="text-size-meta text-muted-foreground">{t(locale, 'historyHint')}</p>
      <div className="overflow-auto rounded-xl border border-border">
        <table className="w-full text-left text-xs">
          <thead className="bg-muted text-muted-foreground">
            <tr>
              <th className="px-2 py-1.5">{t(locale, 'when')}</th>
              <th>{t(locale, 'kind')}</th>
              <th>{t(locale, 'app')}</th>
              <th>{t(locale, 'clientIp')}</th>
              <th>{t(locale, 'gps')}</th>
              <th>{t(locale, 'contacts')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} className="border-t border-border">
                <td className="px-2 py-1.5">{new Date(row.at * 1000).toLocaleString()}</td>
                <td>{row.kind}</td>
                <td>
                  {row.app} {row.version}
                </td>
                <td>{row.client_ip}</td>
                <td>{row.gps || '—'}</td>
                <td className="truncate">{row.contact_id || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
