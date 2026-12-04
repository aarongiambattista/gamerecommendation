import { useCallback, useEffect, useState } from 'react';
import { API_BASE_URL } from '../config';
import type { AuthUser, CloudUserState, ShelfItem, SteamSyncMeta } from '../types';

const TOKEN_KEY = 'nextplay:auth-token:v1';
const USER_KEY = 'nextplay:auth-user:v1';
const SHELF_BOARD_KEY = 'nextplay:shelf:v1:board';
const SHELF_VIDEO_KEY = 'nextplay:shelf:v1:video';
const SHELF_PODCAST_KEY = 'nextplay:shelf:v1:podcast';
const STEAM_META_KEY = 'nextplay:steam-meta:v1';

function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function writeJson<T>(key: string, val: T): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(val));
  } catch {
    // Ignore storage errors
  }
}

function applyCloudStateToLocal(state: CloudUserState): void {
  writeJson(SHELF_BOARD_KEY, state.boardItems || []);
  writeJson(SHELF_VIDEO_KEY, state.videoItems || []);
  writeJson(SHELF_PODCAST_KEY, state.podcastItems || []);
  if (state.steamMeta) {
    writeJson(STEAM_META_KEY, state.steamMeta);
  }
  window.dispatchEvent(new CustomEvent('nextplay-cloud-hydrated'));
}

export function useAuth() {
  const [sessionToken, setSessionToken] = useState<string | null>(() => {
    try {
      return window.localStorage.getItem(TOKEN_KEY);
    } catch {
      return null;
    }
  });
  const [user, setUser] = useState<AuthUser | null>(() =>
    readJson<AuthUser | null>(USER_KEY, null)
  );
  const [verifyingLink, setVerifyingLink] = useState(false);
  const [authBanner, setAuthBanner] = useState<string>('');

  // Handle incoming ?magic_token=... email login link OR refresh existing session from Azure SQL
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const magicToken = params.get('magic_token');

    if (magicToken) {
      params.delete('magic_token');
      const cleanSearch = params.toString();
      const cleanUrl =
        window.location.pathname + (cleanSearch ? `?${cleanSearch}` : '') + window.location.hash;
      window.history.replaceState(null, '', cleanUrl);

      setVerifyingLink(true);
      setAuthBanner('Signing you in from your login link…');

      const guestBoard = readJson<ShelfItem[]>(SHELF_BOARD_KEY, []);
      const guestVideo = readJson<ShelfItem[]>(SHELF_VIDEO_KEY, []);
      const guestPodcast = readJson<ShelfItem[]>(SHELF_PODCAST_KEY, []);
      const guestSteam = readJson<SteamSyncMeta | null>(STEAM_META_KEY, null);

      fetch(`${API_BASE_URL}/api/auth/verify-link`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: magicToken }),
      })
        .then(async (res) => {
          const data = (await res.json()) as {
            ok?: boolean;
            error?: string;
            sessionToken?: string;
            user?: AuthUser;
            state?: CloudUserState;
          };
          if (!res.ok || !data.sessionToken || !data.user) {
            throw new Error(data.error || 'Login link expired or already used.');
          }

          window.localStorage.setItem(TOKEN_KEY, data.sessionToken);
          writeJson(USER_KEY, data.user);
          setSessionToken(data.sessionToken);
          setUser(data.user);

          // If the user had guest shelf items before clicking the login link, merge them into Azure SQL
          if (guestBoard.length > 0 || guestVideo.length > 0 || guestPodcast.length > 0) {
            const mergeRes = await fetch(`${API_BASE_URL}/api/user/state`, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                Authorization: `Bearer ${data.sessionToken}`,
              },
              body: JSON.stringify({
                boardItems: guestBoard,
                videoItems: guestVideo,
                podcastItems: guestPodcast,
                steamMeta: guestSteam,
                mergeOnly: true,
              }),
            });
            if (mergeRes.ok) {
              const merged = (await mergeRes.json()) as { state?: CloudUserState };
              if (merged.state) {
                applyCloudStateToLocal(merged.state);
              }
            } else if (data.state) {
              applyCloudStateToLocal(data.state);
            }
          } else if (data.state) {
            applyCloudStateToLocal(data.state);
          }

          setAuthBanner(`Signed in as ${data.user.email} — your games and recommendations are synced.`);
        })
        .catch((err: unknown) => {
          setAuthBanner(err instanceof Error ? err.message : 'Could not verify login link.');
        })
        .finally(() => {
          setVerifyingLink(false);
        });
      return;
    }

    // Existing session: hydrate latest cloud shelves from Azure SQL
    const existingToken = window.localStorage.getItem(TOKEN_KEY);
    if (!existingToken) return;

    fetch(`${API_BASE_URL}/api/user/state`, {
      headers: { Authorization: `Bearer ${existingToken}` },
    })
      .then(async (res) => {
        if (res.status === 401) {
          window.localStorage.removeItem(TOKEN_KEY);
          window.localStorage.removeItem(USER_KEY);
          setSessionToken(null);
          setUser(null);
          return;
        }
        if (!res.ok) return;
        const data = (await res.json()) as { user?: AuthUser; state?: CloudUserState };
        if (data.user) {
          writeJson(USER_KEY, data.user);
          setUser(data.user);
        }
        if (data.state) {
          applyCloudStateToLocal(data.state);
        }
      })
      .catch(() => {
        // Keep cached local shelf if offline
      });
  }, []);

  const requestLoginLink = useCallback(async (email: string, redirectPath: string) => {
    const res = await fetch(`${API_BASE_URL}/api/auth/request-link`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email: email.trim(),
        redirectPath,
        origin: window.location.origin,
      }),
    });
    const data = (await res.json()) as { ok?: boolean; message?: string; error?: string };
    if (!res.ok) {
      throw new Error(data.error || 'Could not send login link.');
    }
    return data.message || `Login link emailed to ${email.trim()}.`;
  }, []);

  const logout = useCallback(() => {
    try {
      window.localStorage.removeItem(TOKEN_KEY);
      window.localStorage.removeItem(USER_KEY);
    } catch {
      // Ignore
    }
    setSessionToken(null);
    setUser(null);
    setAuthBanner('');
  }, []);

  return {
    user,
    sessionToken,
    verifyingLink,
    authBanner,
    dismissAuthBanner: () => setAuthBanner(''),
    requestLoginLink,
    logout,
  };
}
