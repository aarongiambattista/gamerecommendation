let cachedToken = null;
let tokenExpiresAt = 0;

async function getTwitchToken(clientId, clientSecret) {
  if (cachedToken && Date.now() < tokenExpiresAt - 60000) {
    return cachedToken;
  }
  const url = `https://id.twitch.tv/oauth2/token?client_id=${encodeURIComponent(
    clientId
  )}&client_secret=${encodeURIComponent(clientSecret)}&grant_type=client_credentials`;
  const res = await fetch(url, { method: 'POST' });
  if (!res.ok) return null;
  const data = await res.json();
  if (!data?.access_token) return null;
  cachedToken = data.access_token;
  tokenExpiresAt = Date.now() + (Number(data.expires_in) || 3600) * 1000;
  return cachedToken;
}

module.exports = async function (context, req) {
  const headers = {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'public, max-age=300',
  };

  const clientId = (process.env.TWITCH_CLIENT_ID || '').trim();
  const clientSecret = (process.env.TWITCH_CLIENT_SECRET || '').trim();

  if (!clientId || !clientSecret) {
    context.res = {
      status: 200,
      headers,
      body: { enabled: false, items: [] },
    };
    return;
  }

  const query = req.query && req.query.q ? String(req.query.q).trim() : '';
  if (query.length < 2) {
    context.res = { status: 200, headers, body: { enabled: true, items: [] } };
    return;
  }

  try {
    const token = await getTwitchToken(clientId, clientSecret);
    if (!token) {
      context.res = { status: 200, headers, body: { enabled: true, items: [] } };
      return;
    }

    const sanitized = query.replace(/["\\]/g, '').slice(0, 80);
    const apicalypse = `search "${sanitized}"; fields name,first_release_date,cover.image_id,genres.name,themes.name,game_modes.name,platforms.abbreviation,involved_companies.company.name; limit 8;`;

    const igdbRes = await fetch('https://api.igdb.com/v4/games', {
      method: 'POST',
      headers: {
        'Client-ID': clientId,
        Authorization: `Bearer ${token}`,
        'Content-Type': 'text/plain',
      },
      body: apicalypse,
    });

    if (!igdbRes.ok) {
      context.res = { status: 200, headers, body: { enabled: true, items: [] } };
      return;
    }

    const games = await igdbRes.json();
    const items = (Array.isArray(games) ? games : []).map((g) => {
      const year = g.first_release_date
        ? new Date(g.first_release_date * 1000).getUTCFullYear()
        : 0;
      const studio = g.involved_companies?.[0]?.company?.name || '';
      const platforms = Array.isArray(g.platforms)
        ? g.platforms
            .map((p) => p.abbreviation)
            .filter(Boolean)
            .slice(0, 3)
            .join(', ')
        : '';
      const tags = [
        ...(Array.isArray(g.genres) ? g.genres.map((x) => x.name) : []),
        ...(Array.isArray(g.themes) ? g.themes.map((x) => x.name) : []),
        ...(Array.isArray(g.game_modes) ? g.game_modes.map((x) => x.name) : []),
      ]
        .filter(Boolean)
        .slice(0, 8);

      const metaParts = [year || null, studio || platforms || 'IGDB'].filter(Boolean);

      return {
        id: `igdb-${g.id}`,
        title: g.name,
        year,
        meta: metaParts.join(' · '),
        tags,
        coverUrl: g.cover?.image_id
          ? `https://images.igdb.com/igdb/image/upload/t_cover_big/${g.cover.image_id}.jpg`
          : undefined,
      };
    });

    context.res = { status: 200, headers, body: { enabled: true, items } };
  } catch (err) {
    context.log.error('IGDB proxy error:', err);
    context.res = { status: 200, headers, body: { enabled: true, items: [] } };
  }
};
