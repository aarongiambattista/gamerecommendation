const USER_AGENT = 'Nextplay/1.0 (+https://azurestaticapps.net)';

const NOISE_TAGS = new Set([
  'Steam Achievements',
  'Full controller support',
  'Partial Controller Support',
  'Steam Trading Cards',
  'Steam Cloud',
  'Family Sharing',
  'Great Soundtrack',
  'Singleplayer',
  'Multiplayer',
  'Indie',
  'Action',
  'Adventure',
  'Casual',
  '2D',
  '3D',
  'Controller',
]);

module.exports = async function (context, req) {
  const headers = {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'public, max-age=300',
  };

  try {
    const appIdParam = req.query && req.query.appid ? String(req.query.appid).trim() : '';
    const queryParam = req.query && req.query.q ? String(req.query.q).trim() : '';

    if (appIdParam && /^\d+$/.test(appIdParam)) {
      const [detailsRes, spyRes] = await Promise.allSettled([
        fetch(`https://store.steampowered.com/api/appdetails?appids=${encodeURIComponent(appIdParam)}&l=english`, {
          headers: { 'User-Agent': USER_AGENT },
        }),
        fetch(`https://steamspy.com/api.php?request=appdetails&appid=${encodeURIComponent(appIdParam)}`, {
          headers: { 'User-Agent': USER_AGENT },
        }),
      ]);

      let storeData = null;
      if (detailsRes.status === 'fulfilled' && detailsRes.value.ok) {
        const json = await detailsRes.value.json();
        const entry = json?.[appIdParam];
        if (entry?.success && entry.data) {
          storeData = entry.data;
        }
      }

      let spyData = null;
      if (spyRes.status === 'fulfilled' && spyRes.value.ok) {
        spyData = await spyRes.value.json();
      }

      if (!storeData && (!spyData || !spyData.name)) {
        context.res = { status: 404, headers, body: { error: 'App not found on Steam' } };
        return;
      }

      // Prefer rich user-voted SteamSpy community tags (e.g., "Roguelike Deckbuilder", "Souls-like")
      const spyTags =
        spyData && spyData.tags && typeof spyData.tags === 'object'
          ? Object.entries(spyData.tags)
              .sort((a, b) => Number(b[1]) - Number(a[1]))
              .map(([tag]) => tag)
              .filter((t) => !NOISE_TAGS.has(t))
              .slice(0, 8)
          : [];

      const genres = Array.isArray(storeData?.genres)
        ? storeData.genres.map((g) => g.description).filter(Boolean)
        : [];
      const categories = Array.isArray(storeData?.categories)
        ? storeData.categories.map((c) => c.description).filter(Boolean)
        : [];
      const developers = Array.isArray(storeData?.developers)
        ? storeData.developers
        : spyData?.developer
        ? [String(spyData.developer).split(',')[0].trim()]
        : [];

      const yearMatch = String(storeData?.release_date?.date || '').match(/\b(19\d\d|20\d\d)\b/);

      context.res = {
        status: 200,
        headers,
        body: {
          appId: Number(appIdParam),
          name: storeData?.name || spyData?.name,
          headerImage:
            storeData?.header_image ||
            `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/${appIdParam}/header.jpg`,
          tags: spyTags,
          genres,
          categories,
          developers,
          releaseYear: yearMatch ? Number(yearMatch[1]) : undefined,
        },
      };
      return;
    }

    if (!queryParam || queryParam.length < 2) {
      context.res = { status: 200, headers, body: { items: [] } };
      return;
    }

    const searchUrl = `https://store.steampowered.com/api/storesearch/?term=${encodeURIComponent(
      queryParam.slice(0, 80)
    )}&l=english&cc=US`;
    const res = await fetch(searchUrl, { headers: { 'User-Agent': USER_AGENT } });
    if (!res.ok) {
      context.res = { status: 502, headers, body: { error: 'Steam search unavailable', items: [] } };
      return;
    }

    const data = await res.json();
    const items = (Array.isArray(data?.items) ? data.items : [])
      .filter((item) => item && item.id && item.name)
      .slice(0, 10)
      .map((item) => ({
        appId: item.id,
        name: item.name,
        tinyImage: item.tiny_image || '',
        headerImage: `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/${item.id}/header.jpg`,
        metascore: item.metascore ? Number(item.metascore) || undefined : undefined,
      }));

    context.res = {
      status: 200,
      headers,
      body: { items },
    };
  } catch (err) {
    context.log.error('Steam search error:', err);
    context.res = {
      status: 500,
      headers,
      body: { error: 'Search request failed', items: [] },
    };
  }
};
