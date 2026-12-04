import { useEffect, useState } from 'react';
import { API_BASE_URL } from '../config';
import { BOARD_GAMES } from '../data/boardGames';
import { PODCASTS } from '../data/podcasts';
import { VIDEO_GAMES } from '../data/videoGames';
import type { CatalogGame, GameCategory } from '../types';

const memoryCache: Partial<Record<GameCategory, CatalogGame[]>> = {};

function builtInSeed(category: GameCategory): CatalogGame[] {
  if (category === 'board') return BOARD_GAMES;
  if (category === 'podcast') return PODCASTS;
  return VIDEO_GAMES;
}

function fallbackJsonUrl(category: GameCategory): string {
  if (category === 'board') return '/data/board-games.json';
  if (category === 'podcast') return '/data/podcasts.json';
  return '/data/video-games.json';
}

export function useCatalog(category: GameCategory) {
  const [catalog, setCatalog] = useState<CatalogGame[]>(
    () => memoryCache[category] ?? builtInSeed(category)
  );
  const [loading, setLoading] = useState<boolean>(() => !memoryCache[category]);

  useEffect(() => {
    const cached = memoryCache[category];
    if (cached) {
      setCatalog(cached);
      setLoading(false);
      return;
    }

    let cancelled = false;
    setCatalog(builtInSeed(category));
    setLoading(true);

    // Primary: load live Azure SQL catalog from Python Azure Functions API; fallback to static JSON
    fetch(`${API_BASE_URL}/api/catalog?category=${category}&limit=6000`)
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error('API fallback'))))
      .then((payload: { items?: CatalogGame[] }) => {
        if (!cancelled && Array.isArray(payload.items) && payload.items.length > 0) {
          memoryCache[category] = payload.items;
          setCatalog(payload.items);
          return;
        }
        throw new Error('Empty SQL payload');
      })
      .catch(async () => {
        try {
          const fRes = await fetch(fallbackJsonUrl(category));
          if (!fRes.ok || cancelled) return;
          const fData = (await fRes.json()) as CatalogGame[];
          if (!cancelled && Array.isArray(fData) && fData.length > 0) {
            memoryCache[category] = fData;
            setCatalog(fData);
          }
        } catch {
          // Keep built-in seed catalog
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [category]);

  return { catalog, loading };
}
