import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE_URL } from '../config';
import {
  pickTileColor,
  STEAM_AUTO_LIKE_HOURS,
  STEAM_BARELY_PLAYED_HOURS,
} from '../constants';
import type {
  CatalogGame,
  GameCategory,
  Recommendation,
  ShelfItem,
  ShelfStatus,
  SteamImportedEntry,
  SteamSyncMeta,
} from '../types';

const STORAGE_PREFIX = 'nextplay:shelf:v1:';
const STEAM_META_KEY = 'nextplay:steam-meta:v1';

function readStorage<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function writeStorage<T>(key: string, value: T): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore storage quota errors
  }
}

function classifyPlaytime(hours: number): ShelfStatus {
  if (hours >= STEAM_AUTO_LIKE_HOURS) return 'liked';
  if (hours < STEAM_BARELY_PLAYED_HOURS) return 'barely_played';
  return 'neutral';
}

export function useShelf(
  category: GameCategory,
  catalog: CatalogGame[],
  sessionToken: string | null
) {
  const storageKey = `${STORAGE_PREFIX}${category}`;
  const [items, setItems] = useState<ShelfItem[]>(() => readStorage<ShelfItem[]>(storageKey, []));
  const [steamMeta, setSteamMeta] = useState<SteamSyncMeta | null>(() =>
    category === 'video' ? readStorage<SteamSyncMeta | null>(STEAM_META_KEY, null) : null
  );
  const [skippedIds, setSkippedIds] = useState<string[]>([]);
  const [dampenedTags, setDampenedTags] = useState<Record<string, number>>({});
  const [shuffleSeed, setShuffleSeed] = useState(0);
  const [syncVersion, setSyncVersion] = useState(0);
  const skipNextCloudPush = useRef(false);

  // Reload when switching tabs or when cloud login hydrates localStorage
  useEffect(() => {
    setItems(readStorage<ShelfItem[]>(storageKey, []));
    setSkippedIds([]);
    setDampenedTags({});
    setShuffleSeed(0);
    if (category === 'video') {
      setSteamMeta(readStorage<SteamSyncMeta | null>(STEAM_META_KEY, null));
    }

    const handleHydrated = () => {
      skipNextCloudPush.current = true;
      setItems(readStorage<ShelfItem[]>(storageKey, []));
      if (category === 'video') {
        setSteamMeta(readStorage<SteamSyncMeta | null>(STEAM_META_KEY, null));
      }
    };
    window.addEventListener('nextplay-cloud-hydrated', handleHydrated);
    return () => window.removeEventListener('nextplay-cloud-hydrated', handleHydrated);
  }, [category, storageKey]);

  const persistItems = useCallback(
    (updater: (prev: ShelfItem[]) => ShelfItem[]) => {
      setItems((prev) => {
        const next = updater(prev);
        writeStorage(storageKey, next);
        return next;
      });
      setSyncVersion((v) => v + 1);
    },
    [storageKey]
  );

  const addCatalogGame = useCallback(
    (
      game: CatalogGame,
      status: 'liked' | 'disliked' | 'interested',
      recNote?: string
    ) => {
      persistItems((prev) => {
        const existingIdx = prev.findIndex(
          (p) =>
            p.id === game.id ||
            (game.appId && p.appId === game.appId) ||
            p.title.toLowerCase() === game.title.toLowerCase()
        );
        const newItem: ShelfItem = {
          id: game.id,
          title: game.title,
          meta: game.meta,
          tags: game.tags,
          coverUrl: game.coverUrl,
          tileColor: game.tileColor,
          status,
          source: 'manual',
          manualOverride: true,
          appId: game.appId,
          bggWeight: game.bggWeight,
          minPlayers: game.minPlayers,
          maxPlayers: game.maxPlayers,
          playTimeAvg: game.playTimeAvg,
          recNote,
        };
        if (existingIdx >= 0) {
          const existing = prev[existingIdx];
          const updated = [...prev];
          updated[existingIdx] = {
            ...newItem,
            source: existing.source,
            playtimeHours: existing.playtimeHours,
            meta:
              existing.source === 'steam' && typeof existing.playtimeHours === 'number'
                ? `Steam · ${formatHours(existing.playtimeHours)}`
                : game.meta,
          };
          return updated;
        }
        return [newItem, ...prev];
      });
    },
    [persistItems]
  );

  const updateItemStatus = useCallback(
    (id: string, status: ShelfStatus) => {
      persistItems((prev) =>
        prev.map((item) =>
          item.id === id
            ? {
                ...item,
                status,
                manualOverride: true,
                recNote: status === 'interested' ? item.recNote : undefined,
              }
            : item
        )
      );
    },
    [persistItems]
  );

  const removeItem = useCallback(
    (id: string) => {
      persistItems((prev) => {
        const target = prev.find((i) => i.id === id);
        if (!target) return prev;
        if (target.source === 'steam') {
          return prev.map((i) =>
            i.id === id ? { ...i, status: 'removed', manualOverride: true } : i
          );
        }
        return prev.filter((i) => i.id !== id);
      });
    },
    [persistItems]
  );

  const skipRecommendation = useCallback((id: string) => {
    setSkippedIds((prev) => (prev.includes(id) ? prev : [...prev, id]));
  }, []);

  const lessLikeThis = useCallback((game: CatalogGame, sharedTags: string[]) => {
    setSkippedIds((prev) => (prev.includes(game.id) ? prev : [...prev, game.id]));
    setDampenedTags((prev) => {
      const next = { ...prev };
      const primary = sharedTags.length > 0 ? sharedTags : game.tags.slice(0, 3);
      const primarySet = new Set(primary.map((t) => t.toLowerCase()));
      for (const tag of primary) {
        const k = tag.trim().toLowerCase();
        if (k) next[k] = (next[k] ?? 0) + 1;
      }
      for (const tag of game.tags.slice(0, 5)) {
        const k = tag.trim().toLowerCase();
        if (k && !primarySet.has(k)) {
          next[k] = (next[k] ?? 0) + 0.5;
        }
      }
      return next;
    });
    setShuffleSeed((s) => s + 1);
  }, []);

  const showNewRecommendations = useCallback((currentIds: string[]) => {
    if (currentIds.length > 0) {
      setSkippedIds((prev) => Array.from(new Set([...prev, ...currentIds])));
    }
    setShuffleSeed((s) => s + 1);
  }, []);

  const replaceSkippedIds = useCallback((ids: string[]) => {
    setSkippedIds(ids);
  }, []);

  const clearSkipped = useCallback(() => {
    setSkippedIds([]);
    setDampenedTags({});
    setShuffleSeed(0);
  }, []);

  const importSteamGames = useCallback(
    (
      entries: SteamImportedEntry[],
      meta: Omit<SteamSyncMeta, 'lastSyncedAt'>
    ) => {
      const catalogByAppId = new Map<number, CatalogGame>();
      const catalogByTitle = new Map<string, CatalogGame>();
      for (const vg of catalog) {
        if (vg.appId) catalogByAppId.set(vg.appId, vg);
        catalogByTitle.set(vg.title.toLowerCase(), vg);
      }

      persistItems((prev) => {
        const byAppId = new Map<number, ShelfItem>();
        const manualNonSteam: ShelfItem[] = [];

        for (const existing of prev) {
          if (existing.appId) {
            byAppId.set(existing.appId, existing);
          } else {
            manualNonSteam.push(existing);
          }
        }

        const syncedSteamItems: ShelfItem[] = entries.map((entry) => {
          const prevMatch = byAppId.get(entry.appId);
          const catalogMatch =
            catalogByAppId.get(entry.appId) || catalogByTitle.get(entry.name.toLowerCase());
          const id = catalogMatch ? catalogMatch.id : `vg-${entry.appId}`;
          const autoStatus = classifyPlaytime(entry.playtimeHours);
          const preservedStatus =
            prevMatch && prevMatch.manualOverride ? prevMatch.status : autoStatus;
          const tags =
            (entry.tags && entry.tags.length > 0 ? entry.tags : null) ||
            catalogMatch?.tags ||
            (prevMatch && prevMatch.tags.length > 0 ? prevMatch.tags : []);

          byAppId.delete(entry.appId);

          return {
            id,
            appId: entry.appId,
            title: catalogMatch?.title || entry.name,
            meta: `Steam · ${formatHours(entry.playtimeHours)}`,
            tags,
            coverUrl:
              entry.coverUrl ||
              catalogMatch?.coverUrl ||
              `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/${entry.appId}/header.jpg`,
            tileColor: catalogMatch?.tileColor || pickTileColor(id),
            status: preservedStatus,
            source: 'steam',
            playtimeHours: entry.playtimeHours,
            manualOverride: prevMatch?.manualOverride ?? false,
            recNote: prevMatch?.recNote,
          };
        });

        const leftoverManual = Array.from(byAppId.values());
        return [...leftoverManual, ...manualNonSteam, ...syncedSteamItems];
      });

      const fullMeta: SteamSyncMeta = {
        ...meta,
        lastSyncedAt: new Date().toISOString(),
      };
      setSteamMeta(fullMeta);
      writeStorage(STEAM_META_KEY, fullMeta);
    },
    [catalog, persistItems]
  );

  const syncRecommendationsSnapshot = useCallback(
    (recommendations: Recommendation[]) => {
      if (!sessionToken || syncVersion === 0) return;
      if (skipNextCloudPush.current) {
        skipNextCloudPush.current = false;
        return;
      }
      void fetch(`${API_BASE_URL}/api/user/state`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${sessionToken}`,
        },
        body: JSON.stringify({
          category,
          items,
          steamMeta: category === 'video' ? steamMeta : undefined,
          recommendations,
        }),
      }).catch(() => {
        // Ignore transient network errors; localStorage remains intact
      });
    },
    [category, items, sessionToken, steamMeta, syncVersion]
  );

  const liked = items.filter((i) => i.status === 'liked');
  const disliked = items.filter((i) => i.status === 'disliked');
  const interested = items.filter((i) => i.status === 'interested');
  const neutral = items.filter((i) => i.status === 'neutral');
  const barelyPlayed = items.filter((i) => i.status === 'barely_played');

  const maxPlaytimeHours = items.reduce(
    (max, i) => (i.status !== 'removed' && (i.playtimeHours ?? 0) > max ? i.playtimeHours! : max),
    0
  );

  return {
    items,
    liked,
    disliked,
    interested,
    neutral,
    barelyPlayed,
    skippedIds,
    dampenedTags,
    shuffleSeed,
    maxPlaytimeHours,
    steamMeta,
    addCatalogGame,
    updateItemStatus,
    removeItem,
    skipRecommendation,
    lessLikeThis,
    showNewRecommendations,
    replaceSkippedIds,
    clearSkipped,
    importSteamGames,
    syncRecommendationsSnapshot,
  };
}

export function formatHours(hours: number): string {
  if (hours >= 10) return `${Math.round(hours)} h`;
  if (hours === 0) return '0 h';
  return `${hours.toFixed(1).replace(/\.0$/, '')} h`;
}
