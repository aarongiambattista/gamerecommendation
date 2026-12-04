const USER_AGENT = 'Nextplay/1.0 (+https://azurestaticapps.net)';
const bggCache = new Map();
const CACHE_TTL_MS = 15 * 60 * 1000;

function extractAttr(tagStr, attr) {
  const m = tagStr.match(new RegExp(`${attr}="([^"]*)"`, 'i'));
  return m ? m[1] : '';
}

module.exports = async function (context, req) {
  const headers = {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'public, max-age=300',
  };

  const token = (process.env.BGG_API_TOKEN || '').trim();
  if (!token) {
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

  const cacheKey = query.toLowerCase();
  if (bggCache.has(cacheKey)) {
    const cached = bggCache.get(cacheKey);
    if (Date.now() - cached.ts < CACHE_TTL_MS) {
      context.res = { status: 200, headers, body: cached.payload };
      return;
    }
    bggCache.delete(cacheKey);
  }

  try {
    const authHeaders = {
      'User-Agent': USER_AGENT,
      Authorization: `Bearer ${token}`,
    };

    const searchUrl = `https://boardgamegeek.com/xmlapi2/search?query=${encodeURIComponent(
      query.slice(0, 80)
    )}&type=boardgame`;
    const searchRes = await fetch(searchUrl, { headers: authHeaders });
    if (!searchRes.ok) {
      context.res = { status: 200, headers, body: { enabled: true, items: [] } };
      return;
    }
    const searchXml = await searchRes.text();
    const ids = [];
    const itemRegex = /<item\s+[^>]*id="(\d+)"[^>]*>/gi;
    let match;
    while ((match = itemRegex.exec(searchXml)) !== null && ids.length < 8) {
      ids.push(match[1]);
    }

    if (ids.length === 0) {
      context.res = { status: 200, headers, body: { enabled: true, items: [] } };
      return;
    }

    const thingUrl = `https://boardgamegeek.com/xmlapi2/thing?id=${ids.join(',')}&stats=1`;
    const thingRes = await fetch(thingUrl, { headers: authHeaders });
    if (!thingRes.ok) {
      context.res = { status: 200, headers, body: { enabled: true, items: [] } };
      return;
    }
    const thingXml = await thingRes.text();

    const items = [];
    const blockRegex = /<item\s+type="boardgame"\s+id="(\d+)">([\s\S]*?)<\/item>/gi;
    let bMatch;
    while ((bMatch = blockRegex.exec(thingXml)) !== null) {
      const id = bMatch[1];
      const block = bMatch[2];
      const nameMatch = block.match(/<name\s+type="primary"[^>]*value="([^"]+)"/i);
      const thumbMatch = block.match(/<thumbnail>([\s\S]*?)<\/thumbnail>/i);
      const yearMatch = block.match(/<yearpublished\s+value="(-?\d+)"/i);
      const minPMatch = block.match(/<minplayers\s+value="(\d+)"/i);
      const maxPMatch = block.match(/<maxplayers\s+value="(\d+)"/i);
      const timeMatch = block.match(/<playingtime\s+value="(\d+)"/i);
      const weightMatch = block.match(/<averageweight\s+value="([\d.]+)"/i);

      const tags = [];
      const linkRegex = /<link\s+([^>]+)\/>/gi;
      let lMatch;
      while ((lMatch = linkRegex.exec(block)) !== null) {
        const lType = extractAttr(lMatch[1], 'type');
        const lVal = extractAttr(lMatch[1], 'value');
        if ((lType === 'boardgamemechanic' || lType === 'boardgamecategory') && lVal) {
          tags.push(lVal);
        }
      }

      if (nameMatch) {
        const minP = Number(minPMatch?.[1]) || 1;
        const maxP = Number(maxPMatch?.[1]) || minP;
        const playTime = Number(timeMatch?.[1]) || 45;
        const weight = Math.round((parseFloat(weightMatch?.[1] || '2.3') || 2.3) * 10) / 10;
        const pRange = minP === maxP ? `${minP}p` : `${minP}–${maxP}p`;

        items.push({
          id: `bgg-${id}`,
          title: nameMatch[1].replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#039;/g, "'"),
          year: Number(yearMatch?.[1]) || 0,
          meta: `${pRange} · ${playTime} min · Weight ${weight.toFixed(1)}`,
          tags: tags.slice(0, 8),
          coverUrl: thumbMatch ? thumbMatch[1].trim() : undefined,
          bggWeight: weight,
          minPlayers: minP,
          maxPlayers: maxP,
          playTimeAvg: playTime,
        });
      }
    }

    const payload = { enabled: true, items };
    bggCache.set(cacheKey, { ts: Date.now(), payload });
    context.res = { status: 200, headers, body: payload };
  } catch (err) {
    context.log.error('BGG proxy error:', err);
    context.res = { status: 200, headers, body: { enabled: true, items: [] } };
  }
};
