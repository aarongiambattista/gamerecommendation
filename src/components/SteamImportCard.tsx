import React, { useEffect, useState } from 'react';
import { API_BASE_URL } from '../config';
import type { SteamImportedEntry, SteamSyncMeta } from '../types';
import { AlertIcon, SyncIcon } from './Icons';

interface SteamImportCardProps {
  steamMeta: SteamSyncMeta | null;
  onImported: (
    entries: SteamImportedEntry[],
    meta: Omit<SteamSyncMeta, 'lastSyncedAt'>
  ) => void;
}

interface SteamImportApiPayload {
  code?: string;
  error?: string;
  hasServerApiKey?: boolean;
  profile?: {
    steamId64: string;
    personaName: string;
  };
  games?: SteamImportedEntry[];
  totalGames?: number;
  totalHours?: number;
}

export const SteamImportCard: React.FC<SteamImportCardProps> = ({
  steamMeta,
  onImported,
}) => {
  const [steamInput, setSteamInput] = useState(steamMeta?.steamInput ?? '');
  const [loading, setLoading] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string>(() =>
    steamMeta
      ? `Imported ${steamMeta.importedCount} games · ${steamMeta.totalHours.toLocaleString()} hours played`
      : ''
  );
  const [errorMessage, setErrorMessage] = useState<string>('');

  useEffect(() => {
    if (steamMeta) {
      setSteamInput(steamMeta.steamInput);
      setStatusMessage(
        `Imported ${steamMeta.importedCount} games · ${steamMeta.totalHours.toLocaleString()} hours played`
      );
    }
  }, [steamMeta]);

  const runImport = async (targetInput: string, resync: boolean) => {
    const cleaned = targetInput.trim();
    if (!cleaned) {
      setErrorMessage('Enter your Steam username, profile URL, or 17-digit SteamID64.');
      return;
    }

    setLoading(true);
    setErrorMessage('');
    setStatusMessage('Importing Steam library…');

    try {
      const res = await fetch(`${API_BASE_URL}/api/steam/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          steamInput: cleaned,
          resync,
        }),
      });

      const data = (await res.json()) as SteamImportApiPayload;

      if (!res.ok || !data.games) {
        setStatusMessage('');
        setErrorMessage(
          data.error ||
            "We couldn't read this library. In Steam, set your profile and game details to public, then try again."
        );
        return;
      }

      const totalGames = data.totalGames ?? data.games.length;
      const totalHours = data.totalHours ?? 0;

      onImported(data.games, {
        steamInput: cleaned,
        personaName: data.profile?.personaName || cleaned,
        steamId64: data.profile?.steamId64 || '',
        importedCount: totalGames,
        totalHours,
      });

      setStatusMessage(
        `Imported ${totalGames} ${totalGames === 1 ? 'game' : 'games'} · ${totalHours.toLocaleString()} hours played`
      );
    } catch {
      setStatusMessage('');
      setErrorMessage(
        "We couldn't read this library. In Steam, set your profile and game details to public, then try again."
      );
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void runImport(steamInput, false);
  };

  return (
    <section className="card steam-card" aria-labelledby="steam-import-heading">
      <div className="steam-card__header">
        <h2 id="steam-import-heading" className="section-h2 section-h2--sm">
          Import from Steam
        </h2>
        {steamMeta && (
          <button
            type="button"
            className="btn btn--secondary btn--compact"
            onClick={() => void runImport(steamMeta.steamInput, true)}
            disabled={loading}
          >
            <SyncIcon size={15} />
            <span>Re-sync</span>
          </button>
        )}
      </div>

      <p className="muted-copy">
        Public profile and game details required. Playtime weights your recommendations automatically.
      </p>

      <form onSubmit={handleSubmit} className="steam-form">
        <div className="field-group">
          <label htmlFor="steam-profile-input" className="field-label">
            Steam username, profile URL, or SteamID64
          </label>
          <div className="steam-input-row">
            <input
              id="steam-profile-input"
              type="text"
              className="text-input"
              placeholder="e.g. robinwalker or 76561197960435530"
              value={steamInput}
              onChange={(e) => setSteamInput(e.target.value)}
              autoComplete="off"
              disabled={loading}
            />
            <button type="submit" className="btn btn--primary" disabled={loading}>
              {loading ? 'Importing…' : 'Import'}
            </button>
          </div>
        </div>
      </form>

      <div role="status" aria-live="polite" className="steam-status-region">
        {statusMessage && !errorMessage && (
          <p className="steam-status steam-status--ok">{statusMessage}</p>
        )}
      </div>

      {errorMessage && (
        <div role="alert" className="steam-alert">
          <AlertIcon size={18} className="steam-alert__icon" />
          <span>{errorMessage}</span>
        </div>
      )}
    </section>
  );
};
