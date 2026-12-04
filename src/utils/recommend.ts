import { DISLIKE_PROFILE_WEIGHT } from '../constants';
import type { CatalogGame, FitLabel, Recommendation, ShelfItem } from '../types';

type FeatureVector = Map<string, number>;

export interface RecommendOptions {
  dampenedTags?: Record<string, number>;
  shuffleSeed?: number;
  itemMatchesFilter?: (game: CatalogGame) => boolean;
}

interface VectorSource {
  tags: string[];
  bggWeight?: number;
  minPlayers?: number;
  maxPlayers?: number;
  playTimeAvg?: number;
}

const SYNONYM_MAP: Record<string, string> = {
  'souls-like': 'soulslike',
  'rogue-like': 'roguelike',
  'rogue-lite': 'roguelite',
  'sci-fi': 'science fiction',
  'action-adventure': 'action adventure',
  'co-op': 'online co-op',
  'turn-based combat': 'turn-based',
  'turn-based tactics': 'tactical rpg',
};

export function canonicalTag(raw: string): string {
  const lower = raw.trim().toLowerCase();
  return SYNONYM_MAP[lower] || lower;
}

function seededJitter(id: string, seed: number): number {
  let h = (2166136261 ^ Math.imul(seed, 16777619)) >>> 0;
  for (let i = 0; i < id.length; i++) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  // Deterministic float in [-0.075, +0.075]
  return ((h % 10000) / 10000 - 0.5) * 0.15;
}

/**
 * Converts a game into a sparse IDF-weighted feature vector of tags/mechanics/genres
 * plus (for board games) weight, player count, and play time dimensions.
 */
function buildFeatureVector(
  item: VectorSource,
  idfMap: Map<string, number>
): FeatureVector {
  const vec: FeatureVector = new Map();

  for (const rawTag of item.tags) {
    const cTag = canonicalTag(rawTag);
    if (!cTag) continue;
    const key = `tag:${cTag}`;
    const idf = idfMap.get(cTag) ?? 2.2;
    vec.set(key, Math.max(vec.get(key) ?? 0, idf));
  }

  // Board game structural dimensions per Spec §3.1
  if (typeof item.bggWeight === 'number') {
    if (item.bggWeight < 2.1) vec.set('weight:light', 1.15);
    else if (item.bggWeight <= 3.2) vec.set('weight:medium', 1.15);
    else vec.set('weight:heavy', 1.15);
  }

  if (typeof item.minPlayers === 'number' && typeof item.maxPlayers === 'number') {
    if (item.minPlayers === 1) vec.set('players:solo', 0.7);
    if (item.minPlayers <= 2 && item.maxPlayers === 2) vec.set('players:duel', 1.4);
    if (item.minPlayers <= 4 && item.maxPlayers >= 3) vec.set('players:3to4', 0.6);
    if (item.maxPlayers >= 6) vec.set('players:group', 0.95);
  }

  if (typeof item.playTimeAvg === 'number') {
    if (item.playTimeAvg <= 35) vec.set('time:quick', 0.85);
    else if (item.playTimeAvg <= 90) vec.set('time:standard', 0.85);
    else vec.set('time:epic', 0.85);
  }

  return vec;
}

function computeTagIdf(catalog: CatalogGame[]): Map<string, number> {
  const df = new Map<string, number>();
  const n = Math.max(1, catalog.length);

  for (const g of catalog) {
    const seen = new Set<string>();
    for (const rawTag of g.tags) {
      const c = canonicalTag(rawTag);
      if (c && !seen.has(c)) {
        seen.add(c);
        df.set(c, (df.get(c) ?? 0) + 1);
      }
    }
  }

  const idf = new Map<string, number>();
  for (const [tag, count] of df.entries()) {
    const val = Math.min(3.4, Math.max(0.8, Math.log(1 + n / (2 + count))));
    idf.set(tag, val);
  }
  return idf;
}

function vectorNorm(vec: FeatureVector): number {
  let sumSq = 0;
  for (const val of vec.values()) {
    sumSq += val * val;
  }
  return Math.sqrt(sumSq);
}

function cosineSimilarity(a: FeatureVector, b: FeatureVector, normA?: number, normB?: number): number {
  const na = normA ?? vectorNorm(a);
  const nb = normB ?? vectorNorm(b);
  if (na === 0 || nb === 0) return 0;

  let dot = 0;
  const [smaller, larger] = a.size <= b.size ? [a, b] : [b, a];
  for (const [key, val] of smaller.entries()) {
    const other = larger.get(key);
    if (other !== undefined) {
      dot += val * other;
    }
  }
  return dot / (na * nb);
}

function itemWeight(item: ShelfItem): number {
  if (item.source === 'steam' && typeof item.playtimeHours === 'number' && item.playtimeHours > 0) {
    return 0.75 + 0.55 * Math.log10(1 + item.playtimeHours);
  }
  return 1.0;
}

function normalizeTitle(title: string): string {
  return title.toLowerCase().replace(/[^a-z0-9]/g, '');
}

/**
 * Single replaceable recommendation entry point per Spec §3:
 * recommend(liked, disliked, catalog, allShelfItems, limit, options) -> Recommendation[]
 */
export function recommend(
  liked: ShelfItem[],
  disliked: ShelfItem[],
  catalog: CatalogGame[],
  allShelfItems: ShelfItem[] = [...liked, ...disliked],
  limit = 12,
  options?: RecommendOptions
): Recommendation[] {
  if (liked.length === 0 || catalog.length === 0) {
    return [];
  }

  const dampenedTags = options?.dampenedTags ?? {};
  const shuffleSeed = options?.shuffleSeed ?? 0;

  const idfMap = computeTagIdf(catalog);

  // Backfill tags/attributes from full catalog if an older shelf item came from seed or partial Steam sync
  const catalogByTitle = new Map<string, CatalogGame>();
  const catalogByAppId = new Map<number, CatalogGame>();
  for (const c of catalog) {
    catalogByTitle.set(normalizeTitle(c.title), c);
    if (c.appId) catalogByAppId.set(c.appId, c);
  }

  const hydrateItem = (s: ShelfItem): ShelfItem => {
    const match =
      (s.appId ? catalogByAppId.get(s.appId) : undefined) ||
      catalogByTitle.get(normalizeTitle(s.title));
    if (!match) return s;
    return {
      ...s,
      tags: s.tags.length >= match.tags.length ? s.tags : match.tags,
      bggWeight: s.bggWeight ?? match.bggWeight,
      minPlayers: s.minPlayers ?? match.minPlayers,
      maxPlayers: s.maxPlayers ?? match.maxPlayers,
      playTimeAvg: s.playTimeAvg ?? match.playTimeAvg,
    };
  };

  const hydratedLiked = liked.map(hydrateItem);
  const hydratedDisliked = disliked.map(hydrateItem);

  // Never recommend a game already on the shelf or skipped/discarded
  const excludedIds = new Set<string>();
  const excludedAppIds = new Set<number>();
  const excludedTitles = new Set<string>();

  for (const s of allShelfItems) {
    if (s.status === 'removed') continue;
    excludedIds.add(s.id);
    if (s.appId) excludedAppIds.add(s.appId);
    excludedTitles.add(normalizeTitle(s.title));
  }

  const likedEntries = hydratedLiked.map((item) => {
    const vec = buildFeatureVector(item, idfMap);
    return {
      item,
      vec,
      norm: vectorNorm(vec),
      weight: itemWeight(item),
    };
  });

  const baseProfile: FeatureVector = new Map();

  for (const entry of likedEntries) {
    for (const [k, v] of entry.vec.entries()) {
      baseProfile.set(k, (baseProfile.get(k) ?? 0) + v * entry.weight);
    }
  }

  for (const d of hydratedDisliked) {
    const dVec = buildFeatureVector(d, idfMap);
    for (const [k, v] of dVec.entries()) {
      baseProfile.set(k, (baseProfile.get(k) ?? 0) - v * DISLIKE_PROFILE_WEIGHT);
    }
  }

  const profile: FeatureVector = new Map(baseProfile);
  const hasDampened = Object.keys(dampenedTags).length > 0;

  if (hasDampened) {
    for (const [rawTag, count] of Object.entries(dampenedTags)) {
      if (!count || count <= 0) continue;
      const cTag = canonicalTag(rawTag);
      if (!cTag) continue;
      const key = `tag:${cTag}`;
      const idf = idfMap.get(cTag) ?? 2.0;
      const cur = profile.get(key) ?? 0;
      if (cur > 0) {
        profile.set(key, cur * Math.pow(0.28, count) - 0.35 * count * idf);
      } else {
        profile.set(key, cur - 0.35 * count * idf);
      }
    }

    // Ensure at least some positive signal survives if user dampened every single tag on a tiny shelf
    let hasPositive = false;
    for (const val of profile.values()) {
      if (val > 0.05) {
        hasPositive = true;
        break;
      }
    }
    if (!hasPositive) {
      for (const [k, v] of baseProfile.entries()) {
        if (v > 0) {
          profile.set(k, v * 0.3);
        }
      }
    }
  }

  const profileNorm = vectorNorm(profile);
  if (profileNorm === 0) {
    return [];
  }

  const likedCanonicalTags = new Set(
    hydratedLiked.flatMap((l) => l.tags.map((t) => canonicalTag(t)))
  );

  const rawScored: {
    game: CatalogGame;
    score: number;
    reason: string;
    sharedTags: string[];
    canonTags: string[];
  }[] = [];

  const totalCatalog = catalog.length;

  for (let idx = 0; idx < totalCatalog; idx++) {
    const candidate = catalog[idx];
    if (options?.itemMatchesFilter && !options.itemMatchesFilter(candidate)) {
      continue;
    }
    if (
      excludedIds.has(candidate.id) ||
      (candidate.appId && excludedAppIds.has(candidate.appId)) ||
      excludedTitles.has(normalizeTitle(candidate.title))
    ) {
      continue;
    }

    const candVec = buildFeatureVector(candidate, idfMap);
    const candNorm = vectorNorm(candVec);
    const sim = cosineSimilarity(profile, candVec, profileNorm, candNorm);

    if (sim <= 0.04) {
      continue;
    }

    // Weight by BGG / Steam / IGDB / Podcast rating score & review confidence so higher-scored games win ties!
    const rScore = candidate.ratingScore ?? 78;
    const tRevs = candidate.totalReviews ?? 50;
    const normRating = Math.max(0, Math.min(1, (rScore - 60) / 38));
    const revConf = Math.max(0.15, Math.min(1, Math.log10(1 + Math.max(0, tRevs)) / 4.5));
    const rankBonus = 1 - 0.12 * (idx / totalCatalog);
    const ratingMultiplier = (0.72 + 0.42 * normRating + 0.14 * normRating * revConf) * rankBonus;

    const jitterFactor = shuffleSeed > 0 ? 1 + seededJitter(candidate.id, shuffleSeed) : 1;
    const score = sim * ratingMultiplier * jitterFactor;

    const contributorScores = likedEntries
      .map((le) => ({
        title: le.item.title,
        sim:
          cosineSimilarity(le.vec, candVec, le.norm, candNorm) *
          (0.85 + 0.15 * Math.min(le.weight, 2)),
      }))
      .filter((c) => c.sim > 0)
      .sort((a, b) => b.sim - a.sim);

    const topContributors = contributorScores.slice(0, 2);
    if (topContributors.length === 0) {
      topContributors.push({ title: hydratedLiked[0].title, sim: 0.1 });
    }

    const driverTitles =
      topContributors.length >= 2 && topContributors[1].sim >= topContributors[0].sim * 0.58
        ? `${topContributors[0].title} and ${topContributors[1].title}`
        : topContributors[0].title;

    const sharedTags = candidate.tags
      .filter((t) => likedCanonicalTags.has(canonicalTag(t)))
      .slice(0, 3);

    rawScored.push({
      game: candidate,
      score,
      reason: `Because you liked ${driverTitles}.`,
      sharedTags: sharedTags.length > 0 ? sharedTags : candidate.tags.slice(0, 3),
      canonTags: candidate.tags.slice(0, 3).map(canonicalTag).filter(Boolean),
    });
  }

  rawScored.sort((a, b) => b.score - a.score);

  // Greedy genre-diversity (MMR) selection over top pool so one narrow genre doesn't crowd all 12 cards
  const pool = rawScored.slice(0, Math.max(limit * 6, 72));
  const topResults: typeof rawScored = [];
  const tagSaturation = new Map<string, number>();
  const diversityStrength = hasDampened ? 0.34 : 0.2;

  while (topResults.length < limit && pool.length > 0) {
    let bestIdx = 0;
    let bestAdjusted = -Infinity;

    for (let i = 0; i < pool.length; i++) {
      const item = pool[i];
      let overlap = 0;
      for (const ct of item.canonTags) {
        overlap += tagSaturation.get(ct) ?? 0;
      }
      const adjusted = item.score / (1 + diversityStrength * overlap);
      if (adjusted > bestAdjusted) {
        bestAdjusted = adjusted;
        bestIdx = i;
      }
    }

    const [chosen] = pool.splice(bestIdx, 1);
    topResults.push(chosen);
    for (const ct of chosen.canonTags) {
      tagSaturation.set(ct, (tagSaturation.get(ct) ?? 0) + 1);
    }
  }

  // Sort final batch by rating-weighted score descending so highest-scored matches appear first
  topResults.sort((a, b) => b.score - a.score);
  const count = topResults.length;

  return topResults.map((entry, idx) => {
    let fitLabel: FitLabel;
    if (count <= 2) {
      fitLabel = idx === 0 ? 'Strong match' : 'Good match';
    } else if (idx < Math.ceil(count / 3)) {
      fitLabel = 'Strong match';
    } else if (idx < Math.ceil((2 * count) / 3)) {
      fitLabel = 'Good match';
    } else {
      fitLabel = 'Worth a look';
    }

    return {
      game: entry.game,
      score: entry.score,
      fitLabel,
      reason: entry.reason,
      sharedTags: entry.sharedTags,
    };
  });
}

export function formatRatingBadge(game: CatalogGame): string | null {
  if (game.category === 'board') {
    if (typeof game.ratingScore === 'number' && game.ratingScore > 0) {
      return `BGG ${(game.ratingScore / 10).toFixed(1)}/10`;
    }
    return null;
  }

  if (game.category === 'video') {
    if (
      game.appId &&
      typeof game.positiveReviews === 'number' &&
      typeof game.totalReviews === 'number' &&
      game.totalReviews >= 10
    ) {
      const pct = Math.round((game.positiveReviews / game.totalReviews) * 100);
      return `${pct}% Steam`;
    }
    if (game.appId && typeof game.ratingScore === 'number' && game.ratingScore > 0) {
      return `${Math.round(game.ratingScore)}% Steam`;
    }
    if (typeof game.ratingScore === 'number' && game.ratingScore > 0) {
      return `IGDB ${Math.round(game.ratingScore)}`;
    }
    return null;
  }

  if (game.category === 'podcast') {
    if (typeof game.ratingScore === 'number' && game.ratingScore > 0) {
      if (game.id.startsWith('aud-') || game.platforms?.includes('Audible')) {
        return `Audible ${(game.ratingScore / 20).toFixed(1)}/5`;
      }
      return `Score ${Math.round(game.ratingScore)}`;
    }
  }

  return null;
}
