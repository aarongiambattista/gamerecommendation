const USER_AGENT = 'Nextplay/1.0 (+https://azurestaticapps.net)';
const PRIVATE_OR_HIDDEN_MESSAGE =
  "We couldn't read this library. In Steam, set your profile and game details to public, then try again.";

// Brief in-memory cache (5 minutes) per spec §2
const CACHE_TTL_MS = 5 * 60 * 1000;
const importCache = new Map();

function parseSteamInput(raw) {
  const trimmed = String(raw || '').trim();
  if (!trimmed) return null;

  const profileMatch = trimmed.match(/steamcommunity\.com\/profiles\/(\d{17})/i);
  if (profileMatch) {
    return { type: 'steamid64', value: profileMatch[1] };
  }

  const vanityMatch = trimmed.match(/steamcommunity\.com\/id\/([^/?#]+)/i);
  if (vanityMatch) {
    return { type: 'vanity', value: decodeURIComponent(vanityMatch[1]) };
  }

  if (/^\d{17}$/.test(trimmed)) {
    return { type: 'steamid64', value: trimmed };
  }

  const cleaned = trimmed.replace(/^@/, '').replace(/\/+$/, '');
  if (!/^[a-zA-Z0-9_-]{2,64}$/.test(cleaned)) {
    return { type: 'invalid', value: cleaned };
  }
  return { type: 'vanity', value: cleaned };
}

function extractXmlTag(xml, tag) {
  const cdataRegex = new RegExp(`<${tag}>\\s*<!\\[CDATA\\[([\\s\\S]*?)\\]\\]>\\s*<\\/${tag}>`, 'i');
  const cdataMatch = xml.match(cdataRegex);
  if (cdataMatch) return cdataMatch[1].trim();

  const plainRegex = new RegExp(`<${tag}>([\\s\\S]*?)<\\/${tag}>`, 'i');
  const plainMatch = xml.match(plainRegex);
  return plainMatch ? plainMatch[1].trim() : '';
}

function parseXmlMostPlayed(xml) {
  const games = [];
  const blockRegex = /<mostPlayedGame>([\s\S]*?)<\/mostPlayedGame>/gi;
  let match;
  while ((match = blockRegex.exec(xml)) !== null) {
    const block = match[1];
    const name = extractXmlTag(block, 'gameName');
    const link = extractXmlTag(block, 'gameLink');
    const hoursOnRecordRaw = extractXmlTag(block, 'hoursOnRecord').replace(/,/g, '');
    const hoursPlayedRaw = extractXmlTag(block, 'hoursPlayed').replace(/,/g, '');
    const appIdMatch = link.match(/\/app\/(\d+)/);
    const appId = appIdMatch ? Number(appIdMatch[1]) : 0;
    if (name && appId) {
      const hours = parseFloat(hoursOnRecordRaw) || parseFloat(hoursPlayedRaw) || 0;
      games.push({
        appId,
        name,
        playtimeForeverMinutes: Math.round(hours * 60),
        playtimeHours: Math.round(hours * 10) / 10,
        coverUrl: `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/${appId}/header.jpg`,
      });
    }
  }
  return games;
}

async function fetchWithTimeout(url, timeoutMs = 10000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {
      headers: { 'User-Agent': USER_AGENT, Accept: 'application/json, text/xml, */*' },
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

module.exports = async function (context, req) {
  const headers = {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  };

  try {
    const body = req.body && typeof req.body === 'object' ? req.body : {};
    const serverApiKey = (process.env.STEAM_API_KEY || '').trim();
    const headerKey =
      req.headers && typeof req.headers['x-steam-api-key'] === 'string'
        ? req.headers['x-steam-api-key'].trim()
        : '';
    const bodyKey = typeof body.apiKey === 'string' ? body.apiKey.trim() : '';
    const effectiveApiKey = serverApiKey || headerKey || bodyKey;
    const hasServerApiKey = Boolean(serverApiKey);

    if (req.method === 'GET' && req.query && req.query.status === '1') {
      context.res = {
        status: 200,
        headers,
        body: { ok: true, hasServerApiKey },
      };
      return;
    }

    const rawInput = body.steamInput || body.username || (req.query && req.query.username) || '';
    const resync = Boolean(body.resync || (req.query && req.query.resync === '1'));
    const parsed = parseSteamInput(rawInput);

    if (!parsed || parsed.type === 'invalid') {
      context.res = {
        status: 400,
        headers,
        body: {
          code: 'INVALID_INPUT',
          error: 'Enter a Steam username (vanity URL), profile URL, or 17-digit SteamID64.',
          hasServerApiKey,
        },
      };
      return;
    }

    const cacheKey = `${parsed.type}:${parsed.value.toLowerCase()}:${effectiveApiKey ? 'keyed' : 'xml'}`;
    if (!resync && importCache.has(cacheKey)) {
      const cached = importCache.get(cacheKey);
      if (Date.now() - cached.timestamp < CACHE_TTL_MS) {
        context.res = {
          status: 200,
          headers,
          body: { ...cached.payload, cached: true },
        };
        return;
      }
      importCache.delete(cacheKey);
    }

    let steamId64 = parsed.type === 'steamid64' ? parsed.value : '';
    let personaName = '';
    let privacyState = '';
    let xmlGames = [];
    let xmlNotFound = false;

    // 1. Resolve vanity name via ISteamUser/ResolveVanityURL when Steam Web API key is present
    if (effectiveApiKey && parsed.type === 'vanity') {
      const resolveUrl = `https://api.steampowered.com/ISteamUser/ResolveVanityURL/v0001/?key=${encodeURIComponent(
        effectiveApiKey
      )}&vanityurl=${encodeURIComponent(parsed.value)}`;
      const resolveRes = await fetchWithTimeout(resolveUrl);
      if (resolveRes.status === 401 || resolveRes.status === 403) {
        context.res = {
          status: 401,
          headers,
          body: {
            code: 'INVALID_API_KEY',
            error: 'Steam rejected the Steam Web API key (HTTP 403). Verify your key and try again.',
            hasServerApiKey,
          },
        };
        return;
      }
      if (resolveRes.ok) {
        const resolveJson = await resolveRes.json();
        if (resolveJson?.response?.success === 1 && resolveJson.response.steamid) {
          steamId64 = resolveJson.response.steamid;
        }
      }
    }

    // 2. Also inspect public XML profile (resolves vanity when no key, checks privacyState, and gets personaName)
    const xmlUrl = steamId64
      ? `https://steamcommunity.com/profiles/${encodeURIComponent(steamId64)}?xml=1`
      : `https://steamcommunity.com/id/${encodeURIComponent(parsed.value)}?xml=1`;

    try {
      const xmlRes = await fetchWithTimeout(xmlUrl);
      if (xmlRes.ok) {
        const xmlText = await xmlRes.text();
        const xmlError = extractXmlTag(xmlText, 'error');
        if (xmlError) {
          xmlNotFound = true;
        } else {
          steamId64 = extractXmlTag(xmlText, 'steamID64') || steamId64;
          personaName = extractXmlTag(xmlText, 'steamID') || personaName;
          privacyState = extractXmlTag(xmlText, 'privacyState') || privacyState;
          xmlGames = parseXmlMostPlayed(xmlText);
        }
      }
    } catch (xmlErr) {
      context.log.warn('Steam XML check warning:', xmlErr && xmlErr.message);
    }

    if (!steamId64 || xmlNotFound) {
      context.res = {
        status: 404,
        headers,
        body: {
          code: 'NOT_FOUND',
          error: PRIVATE_OR_HIDDEN_MESSAGE,
          hasServerApiKey,
        },
      };
      return;
    }

    if (privacyState && privacyState !== 'public') {
      context.res = {
        status: 403,
        headers,
        body: {
          code: 'PRIVATE_PROFILE',
          error: PRIVATE_OR_HIDDEN_MESSAGE,
          hasServerApiKey,
        },
      };
      return;
    }

    // 3. Fetch full library via IPlayerService/GetOwnedGames when API key is available
    if (effectiveApiKey) {
      const ownedUrl = `https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/?key=${encodeURIComponent(
        effectiveApiKey
      )}&steamid=${encodeURIComponent(
        steamId64
      )}&include_appinfo=true&include_played_free_games=true&format=json`;

      const ownedRes = await fetchWithTimeout(ownedUrl, 12000);
      if (ownedRes.status === 401 || ownedRes.status === 403) {
        context.res = {
          status: 401,
          headers,
          body: {
            code: 'INVALID_API_KEY',
            error: 'Steam rejected the Steam Web API key (HTTP 403). Verify your key and try again.',
            hasServerApiKey,
          },
        };
        return;
      }

      if (!ownedRes.ok) {
        context.res = {
          status: 502,
          headers,
          body: {
            code: 'UPSTREAM_ERROR',
            error: 'Steam servers did not respond in time. Please try again.',
            hasServerApiKey,
          },
        };
        return;
      }

      const ownedJson = await ownedRes.json();
      const rawGames = ownedJson?.response?.games;

      // Spec §2: If library comes back empty or hidden, show exact error state; do NOT treat private as empty!
      if (!Array.isArray(rawGames) || rawGames.length === 0) {
        context.res = {
          status: 403,
          headers,
          body: {
            code: 'HIDDEN_LIBRARY',
            error: PRIVATE_OR_HIDDEN_MESSAGE,
            hasServerApiKey,
          },
        };
        return;
      }

      const games = rawGames
        .filter((g) => g && g.appid && g.name)
        .map((g) => {
          const mins = Number(g.playtime_forever) || 0;
          return {
            appId: g.appid,
            name: g.name,
            playtimeForeverMinutes: mins,
            playtimeHours: Math.round((mins / 60) * 10) / 10,
            coverUrl: `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/${g.appid}/header.jpg`,
          };
        })
        .sort((a, b) => b.playtimeForeverMinutes - a.playtimeForeverMinutes);

      const totalHours = Math.round(
        games.reduce((sum, g) => sum + g.playtimeForeverMinutes, 0) / 60
      );

      const payload = {
        profile: {
          steamId64,
          personaName: personaName || parsed.value,
        },
        games,
        totalGames: games.length,
        totalHours,
        hasServerApiKey,
      };

      importCache.set(cacheKey, { timestamp: Date.now(), payload });

      context.res = {
        status: 200,
        headers,
        body: payload,
      };
      return;
    }

    // 4. Keyless fallback: if XML had recent games on a public profile, return them; otherwise prompt for API key or show hidden message
    if (xmlGames.length > 0) {
      const totalHours = Math.round(
        xmlGames.reduce((sum, g) => sum + g.playtimeForeverMinutes, 0) / 60
      );
      const payload = {
        profile: {
          steamId64,
          personaName: personaName || parsed.value,
        },
        games: xmlGames.sort((a, b) => b.playtimeForeverMinutes - a.playtimeForeverMinutes),
        totalGames: xmlGames.length,
        totalHours,
        partialXmlOnly: true,
        hasServerApiKey: false,
      };
      importCache.set(cacheKey, { timestamp: Date.now(), payload });
      context.res = {
        status: 200,
        headers,
        body: payload,
      };
      return;
    }

    context.res = {
      status: 503,
      headers,
      body: {
        code: 'MISSING_STEAM_API_KEY',
        error:
          'Steam Web API key required to read full all-time libraries via GetOwnedGames. Set STEAM_API_KEY in Azure Static Web App settings or provide a Steam Web API key below.',
        profile: {
          steamId64,
          personaName: personaName || parsed.value,
        },
        hasServerApiKey: false,
      },
    };
  } catch (err) {
    context.log.error('Steam import error:', err);
    context.res = {
      status: 500,
      headers,
      body: {
        code: 'SERVER_ERROR',
        error: 'Could not connect to Steam. Please try again in a moment.',
      },
    };
  }
};
