import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AuthModal } from './components/AuthModal';
import { CloseIcon, UserIcon } from './components/Icons';
import { ProfileView } from './components/ProfileView';
import { RecommendationsPanel } from './components/RecommendationsPanel';
import { ShelfCard } from './components/ShelfCard';
import { SteamImportCard } from './components/SteamImportCard';
import { useAuth } from './hooks/useAuth';
import { useCatalog } from './hooks/useCatalog';
import { useShelf } from './hooks/useShelf';
import type { ActiveTab, GameCategory, ShelfItem } from './types';
import {
  buildCatalogLookup,
  filterShelfItemsByGenre,
  getGenreGroupsForCategory,
  tagsMatchGroup,
} from './utils/genreFilter';
import { recommend } from './utils/recommend';

function tabFromPathname(pathname: string): ActiveTab {
  if (pathname.startsWith('/video-games')) return 'video';
  if (pathname.startsWith('/podcasts')) return 'podcast';
  if (pathname.startsWith('/profile')) return 'profile';
  return 'board';
}

function pathForTab(tab: ActiveTab): string {
  if (tab === 'video') return '/video-games';
  if (tab === 'podcast') return '/podcasts';
  if (tab === 'profile') return '/profile';
  return '/board-games';
}

export const App: React.FC = () => {
  const [activeTab, setActiveTab] = useState<ActiveTab>(() =>
    tabFromPathname(window.location.pathname)
  );
  const [lastCategory, setLastCategory] = useState<GameCategory>(() => {
    const initial = tabFromPathname(window.location.pathname);
    return initial === 'profile' ? 'board' : initial;
  });
  const [genreFilterId, setGenreFilterId] = useState<string>('all');
  const [authModalOpen, setAuthModalOpen] = useState(false);

  const auth = useAuth();
  const category: GameCategory = activeTab === 'profile' ? lastCategory : activeTab;

  useEffect(() => {
    if (
      window.location.pathname !== '/board-games' &&
      window.location.pathname !== '/video-games' &&
      window.location.pathname !== '/podcasts' &&
      window.location.pathname !== '/profile'
    ) {
      window.history.replaceState(null, '', '/board-games' + window.location.search);
    }
    const handlePopState = () => {
      const next = tabFromPathname(window.location.pathname);
      setActiveTab(next);
      if (next !== 'profile') {
        setLastCategory(next);
      }
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, []);

  const switchToTab = useCallback((next: ActiveTab) => {
    const targetPath = pathForCategoryOrTab(next);
    if (window.location.pathname !== targetPath) {
      window.history.pushState(null, '', targetPath);
    }
    setActiveTab(next);
    if (next !== 'profile') {
      setLastCategory(next);
    }
    setGenreFilterId('all');
  }, []);

  const navigateTab = useCallback(
    (e: React.MouseEvent<HTMLAnchorElement>, next: ActiveTab) => {
      if (
        e.metaKey ||
        e.ctrlKey ||
        e.shiftKey ||
        e.altKey ||
        e.button !== 0
      ) {
        return;
      }
      e.preventDefault();
      switchToTab(next);
    },
    [switchToTab]
  );

  const { catalog } = useCatalog(category);
  const shelf = useShelf(category, catalog, auth.sessionToken);

  const catalogLookup = useMemo(() => buildCatalogLookup(catalog), [catalog]);
  const genreGroups = useMemo(() => getGenreGroupsForCategory(category), [category]);
  const activeGenreGroup = useMemo(
    () => genreGroups.find((g) => g.id === genreFilterId) ?? null,
    [genreFilterId, genreGroups]
  );

  const genreCounts = useMemo(() => {
    const activeShelfItems = shelf.items.filter((i) => i.status !== 'removed');
    const map = new Map<string, number>();
    for (const grp of genreGroups) {
      map.set(grp.id, filterShelfItemsByGenre(activeShelfItems, grp, catalogLookup).length);
    }
    return map;
  }, [catalogLookup, genreGroups, shelf.items]);

  const filteredLiked = useMemo(
    () => filterShelfItemsByGenre(shelf.liked, activeGenreGroup, catalogLookup),
    [activeGenreGroup, catalogLookup, shelf.liked]
  );
  const filteredDisliked = useMemo(
    () => filterShelfItemsByGenre(shelf.disliked, activeGenreGroup, catalogLookup),
    [activeGenreGroup, catalogLookup, shelf.disliked]
  );
  const filteredInterested = useMemo(
    () => filterShelfItemsByGenre(shelf.interested, activeGenreGroup, catalogLookup),
    [activeGenreGroup, catalogLookup, shelf.interested]
  );
  const filteredNeutral = useMemo(
    () => filterShelfItemsByGenre(shelf.neutral, activeGenreGroup, catalogLookup),
    [activeGenreGroup, catalogLookup, shelf.neutral]
  );
  const filteredBarelyPlayed = useMemo(
    () => filterShelfItemsByGenre(shelf.barelyPlayed, activeGenreGroup, catalogLookup),
    [activeGenreGroup, catalogLookup, shelf.barelyPlayed]
  );

  const excludedItems = useMemo(() => {
    const skippedAsItems: ShelfItem[] = shelf.skippedIds.map((id) => ({
      id,
      title: id,
      meta: '',
      tags: [],
      tileColor: '#374151',
      status: 'neutral',
      source: 'manual',
    }));
    return [...shelf.items, ...skippedAsItems];
  }, [shelf.items, shelf.skippedIds]);

  const likedForRecs = filteredLiked.length > 0 ? filteredLiked : shelf.liked;
  const dislikedForRecs = activeGenreGroup ? filteredDisliked : shelf.disliked;

  const recommendations = useMemo(() => {
    const opts = {
      dampenedTags: shelf.dampenedTags,
      shuffleSeed: shelf.shuffleSeed,
      itemMatchesFilter: activeGenreGroup
        ? (g: (typeof catalog)[number]) => tagsMatchGroup(g.tags, activeGenreGroup)
        : undefined,
    };
    const primary = recommend(likedForRecs, dislikedForRecs, catalog, excludedItems, 12, opts);
    if (primary.length > 0 || shelf.skippedIds.length <= 12) {
      return primary;
    }
    const recentSkipped: ShelfItem[] = shelf.skippedIds.slice(-12).map((id) => ({
      id,
      title: id,
      meta: '',
      tags: [],
      tileColor: '#374151',
      status: 'neutral',
      source: 'manual',
    }));
    return recommend(
      likedForRecs,
      dislikedForRecs,
      catalog,
      [...shelf.items, ...recentSkipped],
      12,
      opts
    );
  }, [
    activeGenreGroup,
    catalog,
    dislikedForRecs,
    excludedItems,
    likedForRecs,
    shelf.dampenedTags,
    shelf.items,
    shelf.shuffleSeed,
    shelf.skippedIds,
  ]);

  const handleShowNewRecommendations = useCallback(() => {
    const currentIds = recommendations.map((r) => r.game.id);
    if (currentIds.length === 0) return;
    const testExcluded: ShelfItem[] = [
      ...shelf.items,
      ...Array.from(new Set([...shelf.skippedIds, ...currentIds])).map((id) => ({
        id,
        title: id,
        meta: '',
        tags: [],
        tileColor: '#374151',
        status: 'neutral' as const,
        source: 'manual' as const,
      })),
    ];
    const nextCheck = recommend(likedForRecs, dislikedForRecs, catalog, testExcluded, 1, {
      dampenedTags: shelf.dampenedTags,
      shuffleSeed: shelf.shuffleSeed + 1,
      itemMatchesFilter: activeGenreGroup
        ? (g) => tagsMatchGroup(g.tags, activeGenreGroup)
        : undefined,
    });
    if (nextCheck.length === 0 && shelf.skippedIds.length > 0) {
      shelf.replaceSkippedIds(currentIds);
    }
    shelf.showNewRecommendations(currentIds);
  }, [activeGenreGroup, catalog, dislikedForRecs, likedForRecs, recommendations, shelf]);

  // Persist shelves, Future List, and active recommendations snapshot to Azure SQL when signed in
  useEffect(() => {
    if (!auth.sessionToken || activeTab === 'profile') return;
    const timer = window.setTimeout(() => {
      shelf.syncRecommendationsSnapshot(recommendations);
    }, 350);
    return () => window.clearTimeout(timer);
  }, [activeTab, auth.sessionToken, recommendations, shelf]);

  const starterPicks = useMemo(() => {
    const sourcePool = activeGenreGroup
      ? catalog.filter((c) => tagsMatchGroup(c.tags, activeGenreGroup))
      : catalog;

    if (activeGenreGroup) {
      return sourcePool.slice(0, 4);
    }

    if (category === 'podcast') {
      const podcastTargets = [
        'hardcore history',
        '99% invisible',
        'acquired',
        'darknet diaries',
        'serial',
        'criminal',
      ];
      const matched: typeof catalog = [];
      for (const kw of podcastTargets) {
        const hit = catalog.find(
          (c) => c.title.toLowerCase().includes(kw) && !matched.some((m) => m.id === c.id)
        );
        if (hit) matched.push(hit);
        if (matched.length >= 4) break;
      }
      return matched.length > 0 ? matched : catalog.slice(0, 4);
    }

    const targetTitles =
      category === 'board'
        ? ['wingspan', 'cascadia', 'dune: imperium', 'codenames']
        : ['slay the spire', 'hades', "baldur's gate 3", 'the legend of zelda: breath of the wild'];
    const found = targetTitles
      .map((t) => catalog.find((c) => c.title.toLowerCase() === t))
      .filter((x): x is NonNullable<typeof x> => Boolean(x));
    return found.length > 0 ? found : catalog.slice(0, 4);
  }, [activeGenreGroup, catalog, category]);

  const currentPath = pathForTab(activeTab === 'profile' ? lastCategory : activeTab);
  const totalUnfilteredShelfCount = shelf.liked.length + shelf.disliked.length;

  return (
    <div className="app-shell" data-category={category}>
      <div className="container">
        <header className="site-header">
          <a
            href="/board-games"
            className="wordmark"
            onClick={(e) => navigateTab(e, 'board')}
          >
            Nextplay
          </a>

          <div className="header-controls">
            <nav className="tab-track" aria-label="Categories and Profile">
              <a
                href="/board-games"
                className={`tab-link${activeTab === 'board' ? ' tab-link--active' : ''}`}
                aria-current={activeTab === 'board' ? 'page' : undefined}
                onClick={(e) => navigateTab(e, 'board')}
              >
                Board games
              </a>
              <a
                href="/video-games"
                className={`tab-link${activeTab === 'video' ? ' tab-link--active' : ''}`}
                aria-current={activeTab === 'video' ? 'page' : undefined}
                onClick={(e) => navigateTab(e, 'video')}
              >
                Video games
              </a>
              <a
                href="/podcasts"
                className={`tab-link${activeTab === 'podcast' ? ' tab-link--active' : ''}`}
                aria-current={activeTab === 'podcast' ? 'page' : undefined}
                onClick={(e) => navigateTab(e, 'podcast')}
              >
                Podcasts
              </a>
              <a
                href="/profile"
                className={`tab-link${activeTab === 'profile' ? ' tab-link--active' : ''}`}
                aria-current={activeTab === 'profile' ? 'page' : undefined}
                onClick={(e) => navigateTab(e, 'profile')}
              >
                Profile
              </a>
            </nav>

            <button
              type="button"
              className="btn btn--secondary btn--compact header-auth-btn"
              onClick={() => setAuthModalOpen(true)}
            >
              <UserIcon size={15} />
              <span className="header-auth-btn__label">
                {auth.user ? auth.user.email : 'Sign in / Save'}
              </span>
            </button>
          </div>
        </header>

        {(auth.authBanner || auth.verifyingLink) && (
          <div role="status" aria-live="polite" className="auth-banner">
            <span>{auth.authBanner}</span>
            {!auth.verifyingLink && (
              <button
                type="button"
                className="icon-btn"
                onClick={auth.dismissAuthBanner}
                aria-label="Dismiss notice"
              >
                <CloseIcon size={15} />
              </button>
            )}
          </div>
        )}

        <section className="hero">
          {activeTab === 'profile' ? (
            <>
              <h1 className="hero__title">Your Taste Profile</h1>
              <p className="hero__subtitle">
                A side-by-side breakdown of the board games, video games, and podcasts you gravitate toward — and the genres you bounce off.
              </p>
            </>
          ) : category === 'board' ? (
            <>
              <h1 className="hero__title">
                Tell us the board &amp; card games you love. Find your next game night.
              </h1>
              <p className="hero__subtitle">
                Add tabletop classics, trick-taking favorites, TCGs, or standard-deck card games — filter by Card Games or mechanic across Azure SQL.
              </p>
            </>
          ) : category === 'podcast' ? (
            <>
              <h1 className="hero__title">
                Tell us the podcasts you love. Find your next show.
              </h1>
              <p className="hero__subtitle">
                Add favorite shows and skips, filter by topic, or sign in with your email to sync across {catalog.length.toLocaleString()} podcasts in Azure SQL.
              </p>
            </>
          ) : (
            <>
              <h1 className="hero__title">
                Import your Steam library. Find the game you&apos;ll lose a weekend to.
              </h1>
              <p className="hero__subtitle">
                Pull public Steam playtime, filter by genre like RPG or Strategy, and get rating-weighted recommendations across Azure SQL.
              </p>
            </>
          )}
        </section>

        {activeTab === 'profile' ? (
          <ProfileView onNavigateCategory={(cat) => switchToTab(cat)} />
        ) : (
          <>
            <div className="genre-filter-bar">
              <label htmlFor="genre-filter-select" className="genre-filter-bar__label">
                Filter by {category === 'podcast' ? 'topic' : 'category'}:
              </label>
              <select
                id="genre-filter-select"
                className="genre-select"
                value={genreFilterId}
                onChange={(e) => setGenreFilterId(e.target.value)}
              >
                <option value="all">
                  All {category === 'board' ? 'board & card game categories' : category === 'podcast' ? 'podcast topics' : 'video game genres'}
                </option>
                {genreGroups.map((grp) => {
                  const cnt = genreCounts.get(grp.id) ?? 0;
                  return (
                    <option key={grp.id} value={grp.id}>
                      {grp.label}
                      {cnt > 0 ? ` (${cnt} on shelf)` : ''}
                    </option>
                  );
                })}
              </select>
              {activeGenreGroup && (
                <button
                  type="button"
                  className="btn btn--secondary btn--compact"
                  onClick={() => setGenreFilterId('all')}
                >
                  <CloseIcon size={14} />
                  <span>Clear filter</span>
                </button>
              )}
            </div>

            <main className="workspace-grid">
              <div className="left-column">
                {category === 'video' && (
                  <SteamImportCard
                    steamMeta={shelf.steamMeta}
                    onImported={shelf.importSteamGames}
                  />
                )}

                <ShelfCard
                  category={category}
                  catalog={catalog}
                  activeGenreLabel={activeGenreGroup?.label ?? null}
                  totalShelfCount={totalUnfilteredShelfCount}
                  onClearGenreFilter={() => setGenreFilterId('all')}
                  liked={filteredLiked}
                  disliked={filteredDisliked}
                  interested={filteredInterested}
                  neutral={filteredNeutral}
                  barelyPlayed={filteredBarelyPlayed}
                  maxPlaytimeHours={shelf.maxPlaytimeHours}
                  onAddGame={shelf.addCatalogGame}
                  onUpdateStatus={shelf.updateItemStatus}
                  onRemove={shelf.removeItem}
                />
              </div>

              <div className="right-column">
                <RecommendationsPanel
                  category={category}
                  activeGenreLabel={activeGenreGroup?.label ?? null}
                  hasLikedGames={likedForRecs.length > 0}
                  recommendations={recommendations}
                  starterPicks={starterPicks}
                  skippedCount={shelf.skippedIds.length}
                  dampenedCount={Object.keys(shelf.dampenedTags).length}
                  onLike={(game) => shelf.addCatalogGame(game, 'liked')}
                  onDislike={(game) => shelf.addCatalogGame(game, 'disliked')}
                  onInterested={(game, recNote) => shelf.addCatalogGame(game, 'interested', recNote)}
                  onLessLikeThis={(game, sharedTags) => shelf.lessLikeThis(game, sharedTags)}
                  onSkip={(game) => shelf.skipRecommendation(game.id)}
                  onShowNewRecommendations={handleShowNewRecommendations}
                  onClearSkipped={shelf.clearSkipped}
                />
              </div>
            </main>
          </>
        )}

        <footer className="site-footer">
          <span>Nextplay &bull; Powered by Azure SQL &amp; Python Azure Functions</span>
          <div className="site-footer__links">
            <a href="/help">API Help Page</a>
            <span>&bull;</span>
            <a href="/swagger-ui.html">Swagger UI</a>
          </div>
        </footer>
      </div>

      <AuthModal
        open={authModalOpen}
        user={auth.user}
        currentPath={currentPath}
        onClose={() => setAuthModalOpen(false)}
        onRequestLink={auth.requestLoginLink}
        onLogout={auth.logout}
      />
    </div>
  );
};

function pathForCategoryOrTab(tab: ActiveTab): string {
  return pathForTab(tab);
}

export default App;
