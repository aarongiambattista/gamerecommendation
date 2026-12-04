import React, { useEffect, useMemo, useState } from 'react';
import { useCatalog } from '../hooks/useCatalog';
import { formatHours } from '../hooks/useShelf';
import type { CatalogGame, GameCategory, ShelfItem } from '../types';
import { buildCatalogLookup, getEffectiveTags } from '../utils/genreFilter';
import { CheckIcon, DashIcon } from './Icons';

interface ProfileViewProps {
  onNavigateCategory: (category: GameCategory) => void;
}

interface TagStat {
  label: string;
  weight: number;
  count: number;
  pct: number;
}

interface MediumEvaluation {
  category: GameCategory;
  label: string;
  accentColor: string;
  likedCount: number;
  dislikedCount: number;
  interestedCount: number;
  barelyPlayedCount: number;
  totalSteamHours: number;
  likedSummary: string;
  dislikedSummary: string;
  topLikedTags: TagStat[];
  topDislikedTags: TagStat[];
  favoriteExamples: string[];
  dislikedExamples: string[];
  extraBadges: string[];
}

function readShelfFromStorage(category: GameCategory): ShelfItem[] {
  try {
    const raw = window.localStorage.getItem(`nextplay:shelf:v1:${category}`);
    return raw ? (JSON.parse(raw) as ShelfItem[]) : [];
  } catch {
    return [];
  }
}

function likeItemWeight(item: ShelfItem): number {
  if (item.source === 'steam' && typeof item.playtimeHours === 'number' && item.playtimeHours > 0) {
    return 0.75 + 0.65 * Math.log10(1 + item.playtimeHours);
  }
  return 1.0;
}

function joinNatural(items: string[]): string {
  if (items.length === 0) return '';
  if (items.length === 1) return items[0];
  if (items.length === 2) return `${items[0]} and ${items[1]}`;
  return `${items.slice(0, -1).join(', ')}, and ${items[items.length - 1]}`;
}

function evaluateMedium(
  category: GameCategory,
  label: string,
  accentColor: string,
  items: ShelfItem[],
  catalog: CatalogGame[]
): MediumEvaluation {
  const lookup = buildCatalogLookup(catalog);
  const active = items.filter((i) => i.status !== 'removed');
  const liked = active.filter((i) => i.status === 'liked');
  const disliked = active.filter((i) => i.status === 'disliked');
  const interested = active.filter((i) => i.status === 'interested');
  const barelyPlayed = active.filter((i) => i.status === 'barely_played');

  const totalSteamHours = Math.round(
    active.reduce((sum, i) => sum + (i.playtimeHours ?? 0), 0)
  );

  // Aggregate liked tag weights
  const likedTagMap = new Map<string, { label: string; weight: number; count: number }>();
  for (const item of liked) {
    const w = likeItemWeight(item);
    const tags = getEffectiveTags(item, lookup);
    const seen = new Set<string>();
    for (const rawTag of tags.slice(0, 6)) {
      const key = rawTag.trim().toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      const prev = likedTagMap.get(key);
      if (prev) {
        prev.weight += w;
        prev.count += 1;
      } else {
        likedTagMap.set(key, { label: rawTag.trim(), weight: w, count: 1 });
      }
    }
  }

  const sortedLiked = Array.from(likedTagMap.values()).sort(
    (a, b) => b.weight - a.weight || b.count - a.count
  );
  const maxLikeW = sortedLiked[0]?.weight ?? 1;
  const topLikedTags: TagStat[] = sortedLiked.slice(0, 6).map((t) => ({
    label: t.label,
    weight: t.weight,
    count: t.count,
    pct: Math.max(14, Math.round((t.weight / maxLikeW) * 100)),
  }));

  // Aggregate disliked & bounced-off tag weights (discounting tags the user strongly loves so true dislikes stand out!)
  const dislikeTagMap = new Map<string, { label: string; rawWeight: number; count: number; key: string }>();
  for (const item of disliked) {
    const tags = getEffectiveTags(item, lookup);
    const seen = new Set<string>();
    for (const rawTag of tags.slice(0, 6)) {
      const key = rawTag.trim().toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      const prev = dislikeTagMap.get(key);
      if (prev) {
        prev.rawWeight += 1.4;
        prev.count += 1;
      } else {
        dislikeTagMap.set(key, { label: rawTag.trim(), rawWeight: 1.4, count: 1, key });
      }
    }
  }

  // For Steam libraries, repeated <2h barely-played titles provide a secondary bounce-off signal when explicit dislikes are sparse
  if (category === 'video' && barelyPlayed.length >= 3) {
    for (const item of barelyPlayed) {
      const tags = getEffectiveTags(item, lookup);
      for (const rawTag of tags.slice(0, 4)) {
        const key = rawTag.trim().toLowerCase();
        if (!key) continue;
        const prev = dislikeTagMap.get(key);
        if (prev) {
          prev.rawWeight += 0.28;
          prev.count += 1;
        } else {
          dislikeTagMap.set(key, { label: rawTag.trim(), rawWeight: 0.28, count: 1, key });
        }
      }
    }
  }

  const netDisliked = Array.from(dislikeTagMap.values())
    .map((entry) => {
      const likedEntry = likedTagMap.get(entry.key);
      const netScore = entry.rawWeight - (likedEntry ? likedEntry.weight * 0.42 : 0);
      return { ...entry, netScore };
    })
    .filter((x) => x.netScore > 0.35 && (disliked.length > 0 || x.count >= 2))
    .sort((a, b) => b.netScore - a.netScore || b.count - a.count);

  const maxDisW = netDisliked[0]?.netScore ?? 1;
  const topDislikedTags: TagStat[] = netDisliked.slice(0, 6).map((t) => ({
    label: t.label,
    weight: t.netScore,
    count: t.count,
    pct: Math.max(14, Math.round((t.netScore / maxDisW) * 100)),
  }));

  // Favorite anchor titles (sorted by playtime/weight)
  const sortedLikedItems = [...liked].sort(
    (a, b) => (b.playtimeHours ?? 0) - (a.playtimeHours ?? 0)
  );
  const favoriteExamples = sortedLikedItems.slice(0, 4).map((i) =>
    i.source === 'steam' && typeof i.playtimeHours === 'number' && i.playtimeHours >= 1
      ? `${i.title} (${formatHours(i.playtimeHours)})`
      : i.title
  );

  const dislikedExamples = disliked.slice(0, 4).map((i) => i.title);

  // Board-game structural sweet spots (complexity weight & session length)
  const extraBadges: string[] = [];
  if (category === 'board' && liked.length > 0) {
    const weights: number[] = [];
    const times: number[] = [];
    for (const item of liked) {
      const match = lookup.byId.get(item.id) || lookup.byNormTitle.get(item.title.toLowerCase().replace(/[^a-z0-9]/g, ''));
      const w = item.bggWeight ?? match?.bggWeight;
      const t = item.playTimeAvg ?? match?.playTimeAvg;
      if (typeof w === 'number' && w > 0) weights.push(w);
      if (typeof t === 'number' && t > 0) times.push(t);
    }
    if (weights.length > 0) {
      const avgW = weights.reduce((s, v) => s + v, 0) / weights.length;
      const wTier = avgW < 2.1 ? 'Light' : avgW <= 3.15 ? 'Medium' : 'Medium-Heavy';
      extraBadges.push(`${wTier} complexity (avg ${avgW.toFixed(1)}/5)`);
    }
    if (times.length > 0) {
      const avgT = Math.round(times.reduce((s, v) => s + v, 0) / times.length);
      extraBadges.push(`~${avgT} min typical play time`);
    }
  } else if (category === 'video' && totalSteamHours > 0) {
    extraBadges.push(`${totalSteamHours.toLocaleString()} Steam hours analyzed`);
  }

  // Compose natural-language evaluations
  let likedSummary = '';
  if (liked.length === 0) {
    likedSummary = `No liked ${label.toLowerCase()} added yet.`;
  } else {
    const topNames = topLikedTags.slice(0, 3).map((t) => t.label);
    const favStr = favoriteExamples.slice(0, 2).join(' and ');
    if (category === 'board') {
      likedSummary = `Across ${liked.length} liked board ${liked.length === 1 ? 'game' : 'games'}, you gravitate toward ${joinNatural(topNames)}${extraBadges[0] ? ` with a sweet spot in ${extraBadges[0].toLowerCase()}` : ''}${favStr ? ` — anchored by ${favStr}` : ''}.`;
    } else if (category === 'video') {
      likedSummary = `Across ${liked.length} liked video ${liked.length === 1 ? 'game' : 'games'}${totalSteamHours > 0 ? ` and ${totalSteamHours.toLocaleString()} hours of playtime` : ''}, your strongest pull is ${joinNatural(topNames)}${favStr ? ` — led by ${favStr}` : ''}.`;
    } else {
      likedSummary = `Across ${liked.length} liked ${liked.length === 1 ? 'podcast' : 'podcasts'}, you consistently tune in for ${joinNatural(topNames)}${favStr ? ` — including ${favStr}` : ''}.`;
    }
  }

  let dislikedSummary = '';
  if (disliked.length === 0 && topDislikedTags.length === 0) {
    dislikedSummary = `You haven't marked any ${label.toLowerCase()} as "Didn't like" yet. Mark picks as "Not for me" to map out genres you want filtered down.`;
  } else if (disliked.length > 0 && topDislikedTags.length > 0) {
    const avoidNames = topDislikedTags.slice(0, 3).map((t) => t.label);
    dislikedSummary = `Based on ${disliked.length} ${disliked.length === 1 ? 'item' : 'items'} marked Didn't like${dislikedExamples.length > 0 ? ` (${dislikedExamples.slice(0, 2).join(', ')})` : ''}, you tend to bounce off ${joinNatural(avoidNames)}.`;
  } else if (disliked.length > 0) {
    dislikedSummary = `You passed on ${joinNatural(dislikedExamples.slice(0, 3))}, though their primary genres overlap with other favorites — suggesting execution or pacing mattered more than genre.`;
  } else {
    const avoidNames = topDislikedTags.slice(0, 3).map((t) => t.label);
    dislikedSummary = `You haven't explicitly disliked a video game yet, though your < 2-hour Steam backlog suggests lower stickiness with ${joinNatural(avoidNames)}.`;
  }

  return {
    category,
    label,
    accentColor,
    likedCount: liked.length,
    dislikedCount: disliked.length,
    interestedCount: interested.length,
    barelyPlayedCount: barelyPlayed.length,
    totalSteamHours,
    likedSummary,
    dislikedSummary,
    topLikedTags,
    topDislikedTags,
    favoriteExamples,
    dislikedExamples,
    extraBadges,
  };
}

export const ProfileView: React.FC<ProfileViewProps> = ({ onNavigateCategory }) => {
  const { catalog: boardCatalog } = useCatalog('board');
  const { catalog: videoCatalog } = useCatalog('video');
  const { catalog: podcastCatalog } = useCatalog('podcast');

  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    const onHydrated = () => setRefreshTick((t) => t + 1);
    window.addEventListener('nextplay-cloud-hydrated', onHydrated);
    return () => window.removeEventListener('nextplay-cloud-hydrated', onHydrated);
  }, []);

  const evaluations = useMemo(() => {
    void refreshTick;
    const boardItems = readShelfFromStorage('board');
    const videoItems = readShelfFromStorage('video');
    const podcastItems = readShelfFromStorage('podcast');

    return [
      evaluateMedium('board', 'Board games', '#C2410C', boardItems, boardCatalog),
      evaluateMedium('video', 'Video games', '#4338CA', videoItems, videoCatalog),
      evaluateMedium('podcast', 'Podcasts', '#0F766E', podcastItems, podcastCatalog),
    ];
  }, [boardCatalog, podcastCatalog, refreshTick, videoCatalog]);

  const totalLiked = evaluations.reduce((s, e) => s + e.likedCount, 0);
  const totalDisliked = evaluations.reduce((s, e) => s + e.dislikedCount, 0);
  const totalFuture = evaluations.reduce((s, e) => s + e.interestedCount, 0);
  const steamHours = evaluations[1].totalSteamHours;

  const overallHeadline = useMemo(() => {
    const topAcross = evaluations
      .flatMap((e) => e.topLikedTags.slice(0, 2).map((t) => t.label))
      .slice(0, 4);
    if (topAcross.length === 0) {
      return 'Start rating board games, video games, or podcasts to build your taste profile.';
    }
    return `Core affinities: ${joinNatural(topAcross)}`;
  }, [evaluations]);

  return (
    <div className="profile-page">
      <section className="card profile-summary-card" aria-label="Taste overview">
        <div className="profile-summary__top">
          <div>
            <h2 className="section-h2 profile-summary__title">{overallHeadline}</h2>
            <p className="muted-copy profile-summary__sub">
              Synthesized from your shelves, manual ratings, and Steam playtime across all three mediums.
            </p>
          </div>
          <div className="profile-stat-pills">
            <span className="profile-stat-pill">
              <strong>{totalLiked}</strong> Liked
            </span>
            <span className="profile-stat-pill">
              <strong>{totalDisliked}</strong> Didn&apos;t like
            </span>
            <span className="profile-stat-pill">
              <strong>{totalFuture}</strong> Future list
            </span>
            {steamHours > 0 && (
              <span className="profile-stat-pill">
                <strong>{steamHours.toLocaleString()} h</strong> Steam playtime
              </span>
            )}
          </div>
        </div>
      </section>

      {/* SECTION 1: TYPES YOU LIKE */}
      <section className="profile-section" aria-labelledby="profile-likes-heading">
        <div className="profile-section__header">
          <div className="profile-section__title-row">
            <CheckIcon size={20} />
            <h2 id="profile-likes-heading" className="section-h2">
              Types you like
            </h2>
          </div>
          <p className="muted-copy">
            Genres, mechanics, and topics weighted by your liked shelves and playtime depth.
          </p>
        </div>

        <div className="profile-cards-grid">
          {evaluations.map((ev) => (
            <article key={`like-${ev.category}`} className="card profile-medium-card">
              <div className="profile-medium__header">
                <h3 className="profile-medium__title">{ev.label}</h3>
                <span className="shelf-group__count">{ev.likedCount} liked</span>
              </div>

              <p className="profile-medium__narrative">{ev.likedSummary}</p>

              {ev.extraBadges.length > 0 && (
                <div className="tag-list">
                  {ev.extraBadges.map((b) => (
                    <span key={b} className="tag-chip">
                      {b}
                    </span>
                  ))}
                </div>
              )}

              {ev.topLikedTags.length > 0 ? (
                <ul className="profile-bars" aria-label={`Top liked ${ev.label} genres`}>
                  {ev.topLikedTags.map((t) => (
                    <li key={t.label} className="profile-bar-row">
                      <div className="profile-bar-row__top">
                        <span className="profile-bar-row__name">{t.label}</span>
                        <span className="profile-bar-row__count">
                          {t.count} {t.count === 1 ? 'item' : 'items'}
                        </span>
                      </div>
                      <div className="playtime-track" aria-hidden="true">
                        <div
                          className="playtime-fill"
                          style={{ width: `${t.pct}%`, backgroundColor: ev.accentColor }}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <button
                  type="button"
                  className="btn btn--secondary btn--compact"
                  onClick={() => onNavigateCategory(ev.category)}
                >
                  Add liked {ev.label.toLowerCase()}
                </button>
              )}

              {ev.favoriteExamples.length > 0 && (
                <div className="profile-anchors">
                  <span className="profile-anchors__label">Top anchors:</span>{' '}
                  <span>{ev.favoriteExamples.join(' · ')}</span>
                </div>
              )}
            </article>
          ))}
        </div>
      </section>

      {/* SECTION 2: TYPES YOU DON'T LIKE */}
      <section className="profile-section" aria-labelledby="profile-dislikes-heading">
        <div className="profile-section__header">
          <div className="profile-section__title-row">
            <DashIcon size={20} />
            <h2 id="profile-dislikes-heading" className="section-h2">
              Types you don&apos;t like
            </h2>
          </div>
          <p className="muted-copy">
            Genres, mechanics, and topics that steer recommendations away based on your Didn&apos;t like choices and unplayed backlog patterns.
          </p>
        </div>

        <div className="profile-cards-grid">
          {evaluations.map((ev) => (
            <article key={`dislike-${ev.category}`} className="card profile-medium-card">
              <div className="profile-medium__header">
                <h3 className="profile-medium__title">{ev.label}</h3>
                <span className="shelf-group__count">{ev.dislikedCount} didn&apos;t like</span>
              </div>

              <p className="profile-medium__narrative">{ev.dislikedSummary}</p>

              {ev.topDislikedTags.length > 0 ? (
                <ul className="profile-bars" aria-label={`Avoided ${ev.label} genres`}>
                  {ev.topDislikedTags.map((t) => (
                    <li key={t.label} className="profile-bar-row">
                      <div className="profile-bar-row__top">
                        <span className="profile-bar-row__name">{t.label}</span>
                        <span className="profile-bar-row__count">
                          {t.count} {t.count === 1 ? 'signal' : 'signals'}
                        </span>
                      </div>
                      <div className="playtime-track" aria-hidden="true">
                        <div
                          className="playtime-fill"
                          style={{ width: `${t.pct}%`, backgroundColor: '#6B6256' }}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <button
                  type="button"
                  className="btn btn--secondary btn--compact"
                  onClick={() => onNavigateCategory(ev.category)}
                >
                  Review {ev.label.toLowerCase()}
                </button>
              )}

              {ev.dislikedExamples.length > 0 && (
                <div className="profile-anchors">
                  <span className="profile-anchors__label">Passed on:</span>{' '}
                  <span>{ev.dislikedExamples.join(' · ')}</span>
                </div>
              )}
            </article>
          ))}
        </div>
      </section>
    </div>
  );
};
