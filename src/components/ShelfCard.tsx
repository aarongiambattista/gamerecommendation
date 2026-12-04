import React, { useEffect, useMemo, useRef, useState } from 'react';
import { API_BASE_URL } from '../config';
import { pickTileColor, STEAM_AUTO_LIKE_HOURS, STEAM_BARELY_PLAYED_HOURS } from '../constants';
import type { CatalogGame, GameCategory, ShelfItem, ShelfStatus } from '../types';
import { CoverTile } from './CoverTile';
import {
  BookmarkIcon,
  CheckIcon,
  CloseIcon,
  DashIcon,
  PlayedCheckIcon,
  SearchIcon,
} from './Icons';

interface ShelfCardProps {
  category: GameCategory;
  catalog: CatalogGame[];
  activeGenreLabel?: string | null;
  totalShelfCount?: number;
  onClearGenreFilter?: () => void;
  liked: ShelfItem[];
  disliked: ShelfItem[];
  interested: ShelfItem[];
  neutral: ShelfItem[];
  barelyPlayed: ShelfItem[];
  maxPlaytimeHours: number;
  onAddGame: (game: CatalogGame, status: 'liked' | 'disliked' | 'interested') => void;
  onUpdateStatus: (id: string, status: ShelfStatus) => void;
  onRemove: (id: string) => void;
}

export const ShelfCard: React.FC<ShelfCardProps> = ({
  category,
  catalog,
  activeGenreLabel,
  totalShelfCount,
  onClearGenreFilter,
  liked,
  disliked,
  interested,
  neutral,
  barelyPlayed,
  maxPlaytimeHours,
  onAddGame,
  onUpdateStatus,
  onRemove,
}) => {
  const [leftTab, setLeftTab] = useState<'shelf' | 'future'>('shelf');
  const [playedPromptId, setPlayedPromptId] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [selectedGame, setSelectedGame] = useState<CatalogGame | null>(null);
  const [sentiment, setSentiment] = useState<'liked' | 'disliked'>('liked');
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [remoteResults, setRemoteResults] = useState<CatalogGame[]>([]);
  const [activeIndex, setActiveIndex] = useState(0);
  const [showExtraGroups, setShowExtraGroups] = useState(false);
  const comboboxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setPlayedPromptId(null);
  }, [category]);

  const localMatches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    const normQ = q.replace(/[^a-z0-9]/g, '');
    const exactOrPrefix: CatalogGame[] = [];
    const wordPrefixOrHost: CatalogGame[] = [];
    const containsTitle: CatalogGame[] = [];
    const containsTag: CatalogGame[] = [];

    for (const g of catalog) {
      const lowerTitle = g.title.toLowerCase();
      const normTitle = lowerTitle.replace(/[^a-z0-9]/g, '');
      const lowerMeta = g.meta.toLowerCase();

      if (lowerTitle.startsWith(q) || (normQ.length >= 2 && normTitle.startsWith(normQ))) {
        exactOrPrefix.push(g);
      } else if (lowerTitle.includes(` ${q}`) || lowerMeta.includes(q)) {
        wordPrefixOrHost.push(g);
      } else if (lowerTitle.includes(q) || (normQ.length >= 3 && normTitle.includes(normQ))) {
        containsTitle.push(g);
      } else if (q.length >= 3 && g.tags.some((t) => t.toLowerCase().includes(q))) {
        containsTag.push(g);
      }
      if (exactOrPrefix.length >= 8) break;
    }

    return [...exactOrPrefix, ...wordPrefixOrHost, ...containsTitle, ...containsTag].slice(0, 8);
  }, [catalog, query]);

  // DB-first + Read-Through API search via Python Azure Function App (/api/games/search)
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2 || selectedGame?.title === q) {
      setRemoteResults([]);
      return;
    }

    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const res = await fetch(
          `${API_BASE_URL}/api/games/search?category=${category}&q=${encodeURIComponent(q)}&limit=8`
        );
        if (!res.ok || cancelled) return;
        const data = (await res.json()) as { items?: CatalogGame[] };
        if (!cancelled && Array.isArray(data.items)) {
          setRemoteResults(
            data.items.map((item) => ({
              ...item,
              category,
              tileColor: item.tileColor || pickTileColor(item.id),
            }))
          );
        }
      } catch {
        // Local catalog suggestions still work immediately
      }
    }, 220);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [category, query, selectedGame]);

  const combinedSuggestions = useMemo(() => {
    const merged = [...localMatches];
    const seenTitles = new Set(merged.map((m) => m.title.toLowerCase()));
    for (const r of remoteResults) {
      if (!seenTitles.has(r.title.toLowerCase())) {
        seenTitles.add(r.title.toLowerCase());
        merged.push(r);
      }
    }
    return merged.slice(0, 8);
  }, [localMatches, remoteResults]);

  useEffect(() => {
    const handleOutside = (e: MouseEvent) => {
      if (comboboxRef.current && !comboboxRef.current.contains(e.target as Node)) {
        setDropdownOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, []);

  const chooseCandidate = (candidate: CatalogGame) => {
    setSelectedGame(candidate);
    setQuery(candidate.title);
    setDropdownOpen(false);
  };

  const handleAddSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = query.trim();
    if (!trimmed) return;

    const target =
      selectedGame && selectedGame.title.toLowerCase() === trimmed.toLowerCase()
        ? selectedGame
        : combinedSuggestions[0] ?? {
            id: `custom-${category}-${trimmed.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
            category,
            title: trimmed,
            year: 0,
            meta:
              category === 'board'
                ? 'Board game'
                : category === 'podcast'
                  ? 'Podcast'
                  : 'Video game',
            tags:
              category === 'board'
                ? ['Hand Management']
                : category === 'podcast'
                  ? ['Society & Culture']
                  : ['Action-Adventure'],
            tileColor: pickTileColor(trimmed),
          };

    onAddGame(target, sentiment);
    setQuery('');
    setSelectedGame(null);
    setDropdownOpen(false);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (!dropdownOpen || combinedSuggestions.length === 0) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % combinedSuggestions.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((prev) => (prev - 1 + combinedSuggestions.length) % combinedSuggestions.length);
    } else if (e.key === 'Enter' && combinedSuggestions[activeIndex]) {
      e.preventDefault();
      chooseCandidate(combinedSuggestions[activeIndex]);
    } else if (e.key === 'Escape') {
      setDropdownOpen(false);
    }
  };

  const renderShelfRow = (item: ShelfItem, isDislikedSection = false) => {
    const showPlaytimeBar =
      item.source === 'steam' &&
      typeof item.playtimeHours === 'number' &&
      item.playtimeHours > 0 &&
      maxPlaytimeHours > 0;
    const barWidthPct = showPlaytimeBar
      ? Math.max(6, Math.min(100, Math.round((item.playtimeHours! / maxPlaytimeHours) * 100)))
      : 0;

    return (
      <li key={item.id} className="shelf-row">
        <CoverTile
          title={item.title}
          coverUrl={item.coverUrl}
          tileColor={item.tileColor}
          disliked={isDislikedSection}
          variant="thumb"
        />
        <div className="shelf-row__body">
          <div className="shelf-row__title">{item.title}</div>
          <div className="shelf-row__meta">{item.meta}</div>
          {showPlaytimeBar && (
            <div className="playtime-track" aria-hidden="true">
              <div className="playtime-fill" style={{ width: `${barWidthPct}%` }} />
            </div>
          )}
        </div>
        <div className="shelf-row__actions">
          {item.status !== 'liked' && (
            <button
              type="button"
              className="icon-btn"
              onClick={() => onUpdateStatus(item.id, 'liked')}
              aria-label={`Mark ${item.title} as liked`}
              title="Move to Liked"
            >
              <CheckIcon size={16} />
            </button>
          )}
          {item.status !== 'disliked' && (
            <button
              type="button"
              className="icon-btn"
              onClick={() => onUpdateStatus(item.id, 'disliked')}
              aria-label={`Mark ${item.title} as didn't like`}
              title="Move to Didn't like"
            >
              <DashIcon size={16} />
            </button>
          )}
          <button
            type="button"
            className="icon-btn"
            onClick={() => onRemove(item.id)}
            aria-label={`Remove ${item.title}`}
            title="Remove"
          >
            <CloseIcon size={16} />
          </button>
        </div>
      </li>
    );
  };

  const renderFutureRow = (item: ShelfItem) => {
    const isPrompting = playedPromptId === item.id;
    const isPodcast = category === 'podcast';
    const actionLabel = isPodcast ? 'Mark as listened' : 'Mark as played';

    return (
      <li key={item.id} className="future-row">
        <div className="future-row__main">
          <CoverTile
            title={item.title}
            coverUrl={item.coverUrl}
            tileColor={item.tileColor}
            variant="thumb"
          />
          <div className="shelf-row__body">
            <div className="shelf-row__title">{item.title}</div>
            <div className="shelf-row__meta">{item.meta}</div>
            {item.recNote && <div className="future-row__note">{item.recNote}</div>}
          </div>
          <div className="shelf-row__actions">
            <button
              type="button"
              className={`icon-btn${isPrompting ? ' icon-btn--active' : ''}`}
              onClick={() => setPlayedPromptId(isPrompting ? null : item.id)}
              aria-label={`${actionLabel}: ${item.title}`}
              aria-expanded={isPrompting}
              title={actionLabel}
            >
              <PlayedCheckIcon size={17} />
            </button>
            <button
              type="button"
              className="icon-btn"
              onClick={() => onRemove(item.id)}
              aria-label={`Remove ${item.title} from Future List`}
              title="Remove from Future List"
            >
              <CloseIcon size={16} />
            </button>
          </div>
        </div>

        {isPrompting && (
          <div className="future-played-prompt" role="group" aria-label={`Rate ${item.title}`}>
            <span className="future-played-prompt__label">
              {isPodcast ? 'Listened to it? How was it:' : 'Played it? How was it:'}
            </span>
            <div className="future-played-prompt__btns">
              <button
                type="button"
                className="btn btn--primary btn--compact"
                onClick={() => {
                  setPlayedPromptId(null);
                  onUpdateStatus(item.id, 'liked');
                }}
              >
                <CheckIcon size={15} />
                <span>Liked it</span>
              </button>
              <button
                type="button"
                className="btn btn--secondary btn--compact"
                onClick={() => {
                  setPlayedPromptId(null);
                  onUpdateStatus(item.id, 'disliked');
                }}
              >
                <DashIcon size={15} />
                <span>Didn&apos;t like</span>
              </button>
            </div>
          </div>
        )}
      </li>
    );
  };

  const searchInputId = `shelf-search-${category}`;
  const listboxId = `shelf-listbox-${category}`;
  const extraCount = neutral.length + barelyPlayed.length;
  const shelfCount = liked.length + disliked.length;

  return (
    <section className="card shelf-card" aria-label="Shelf and Future List">
      <div className="shelf-subtabs" role="tablist" aria-label="Shelf views">
        <button
          type="button"
          role="tab"
          aria-selected={leftTab === 'shelf'}
          className={`shelf-subtab${leftTab === 'shelf' ? ' shelf-subtab--active' : ''}`}
          onClick={() => setLeftTab('shelf')}
        >
          <span>Your shelf</span>
          <span className="shelf-subtab__badge">{shelfCount}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={leftTab === 'future'}
          className={`shelf-subtab${leftTab === 'future' ? ' shelf-subtab--active' : ''}`}
          onClick={() => setLeftTab('future')}
        >
          <BookmarkIcon size={15} />
          <span>Future list</span>
          <span className="shelf-subtab__badge">{interested.length}</span>
        </button>
      </div>

      {activeGenreLabel && (
        <div className="shelf-filter-notice" role="status">
          <span>
            Filtered to <strong>{activeGenreLabel}</strong>
            {typeof totalShelfCount === 'number' ? ` (${shelfCount} of ${totalShelfCount})` : ''}
          </span>
          {onClearGenreFilter && (
            <button type="button" className="text-link-btn" onClick={onClearGenreFilter}>
              Show all
            </button>
          )}
        </div>
      )}

      {leftTab === 'shelf' ? (
        <>
          <form onSubmit={handleAddSubmit} className="add-game-form">
            <div className="field-group" ref={comboboxRef}>
              <label htmlFor={searchInputId} className="field-label">
                Add a{' '}
                {category === 'board'
                  ? 'board or card game'
                  : category === 'podcast'
                    ? 'podcast'
                    : 'video game'}{' '}
                ({catalog.length.toLocaleString()} in SQL)
              </label>
              <div className="search-input-wrap">
                <SearchIcon size={18} className="search-input-icon" />
                <input
                  id={searchInputId}
                  type="text"
                  role="combobox"
                  aria-expanded={dropdownOpen && combinedSuggestions.length > 0}
                  aria-controls={listboxId}
                  aria-autocomplete="list"
                  className="text-input text-input--with-icon"
                  placeholder={
                    category === 'board'
                      ? 'Search Wingspan, Magic: The Gathering, Euchre, SCOUT…'
                      : category === 'podcast'
                        ? 'Search Hardcore History, West Cork, 99% Invisible, Acquired…'
                        : 'Search Slay the Spire, Zelda, Hades, Bloodborne…'
                  }
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setSelectedGame(null);
                    setDropdownOpen(true);
                    setActiveIndex(0);
                  }}
                  onFocus={() => {
                    if (query.trim()) setDropdownOpen(true);
                  }}
                  onKeyDown={handleKeyDown}
                  autoComplete="off"
                />
              </div>

              {dropdownOpen && combinedSuggestions.length > 0 && (
                <ul id={listboxId} role="listbox" className="typeahead-menu">
                  {combinedSuggestions.map((item, idx) => (
                    <li
                      key={item.id}
                      role="option"
                      aria-selected={idx === activeIndex}
                      className={`typeahead-option${idx === activeIndex ? ' typeahead-option--active' : ''}`}
                      onMouseDown={(e) => {
                        e.preventDefault();
                        chooseCandidate(item);
                      }}
                    >
                      <CoverTile
                        title={item.title}
                        coverUrl={item.coverUrl}
                        tileColor={item.tileColor}
                        variant="thumb"
                      />
                      <div className="typeahead-option__text">
                        <span className="typeahead-option__title">{item.title}</span>
                        <span className="typeahead-option__meta">{item.meta}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <fieldset className="sentiment-fieldset">
              <legend className="sr-only">How did you feel about this game?</legend>
              <div className="sentiment-toggle">
                <button
                  type="button"
                  className={`sentiment-choice${sentiment === 'liked' ? ' sentiment-choice--selected' : ''}`}
                  aria-pressed={sentiment === 'liked'}
                  onClick={() => setSentiment('liked')}
                >
                  <CheckIcon size={16} />
                  <span>I liked it</span>
                </button>
                <button
                  type="button"
                  className={`sentiment-choice${sentiment === 'disliked' ? ' sentiment-choice--selected' : ''}`}
                  aria-pressed={sentiment === 'disliked'}
                  onClick={() => setSentiment('disliked')}
                >
                  <DashIcon size={16} />
                  <span>I didn&apos;t like it</span>
                </button>
              </div>
            </fieldset>

            <button
              type="submit"
              className="btn btn--primary btn--full"
              disabled={!query.trim()}
            >
              Add
            </button>
          </form>

          <div className="shelf-groups">
            <div className="shelf-group">
              <div className="shelf-group__header">
                <CheckIcon size={16} />
                <h3 className="shelf-group__title">Liked</h3>
                <span className="shelf-group__count">{liked.length}</span>
              </div>
              {liked.length === 0 ? (
                <p className="shelf-empty-note">
                  No liked {category === 'podcast' ? 'podcasts' : 'games'} yet.
                </p>
              ) : (
                <ul className="shelf-list">{liked.map((item) => renderShelfRow(item, false))}</ul>
              )}
            </div>

            <div className="shelf-group">
              <div className="shelf-group__header">
                <DashIcon size={16} />
                <h3 className="shelf-group__title">Didn&apos;t like</h3>
                <span className="shelf-group__count">{disliked.length}</span>
              </div>
              {disliked.length === 0 ? (
                <p className="shelf-empty-note">
                  Add {category === 'podcast' ? 'shows' : 'games'} you bounced off to steer results away.
                </p>
              ) : (
                <ul className="shelf-list">{disliked.map((item) => renderShelfRow(item, true))}</ul>
              )}
            </div>

            {category === 'video' && extraCount > 0 && (
              <div className="shelf-extra-steam">
                <button
                  type="button"
                  className="btn btn--secondary btn--full"
                  aria-expanded={showExtraGroups}
                  onClick={() => setShowExtraGroups((v) => !v)}
                >
                  {showExtraGroups
                    ? `Hide unranked Steam games (${extraCount})`
                    : `Review unranked Steam games (${extraCount})`}
                </button>

                {showExtraGroups && (
                  <div className="shelf-extra-steam__lists">
                    {neutral.length > 0 && (
                      <div className="shelf-group">
                        <div className="shelf-group__header">
                          <h3 className="shelf-group__title">
                            Played {STEAM_BARELY_PLAYED_HOURS}–{STEAM_AUTO_LIKE_HOURS} h
                          </h3>
                          <span className="shelf-group__count">{neutral.length}</span>
                        </div>
                        <ul className="shelf-list">
                          {neutral.map((item) => renderShelfRow(item, false))}
                        </ul>
                      </div>
                    )}

                    {barelyPlayed.length > 0 && (
                      <div className="shelf-group">
                        <div className="shelf-group__header">
                          <h3 className="shelf-group__title">
                            Barely played (&lt; {STEAM_BARELY_PLAYED_HOURS} h)
                          </h3>
                          <span className="shelf-group__count">{barelyPlayed.length}</span>
                        </div>
                        <ul className="shelf-list">
                          {barelyPlayed.map((item) => renderShelfRow(item, false))}
                        </ul>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </>
      ) : (
        <div className="future-list-panel">
          <p className="muted-copy">
            {category === 'podcast' ? 'Podcasts' : 'Games'} you marked <strong>Interested In</strong> from recommendations. Click the check-circle icon when you&apos;ve {category === 'podcast' ? 'listened to' : 'played'} one to rate it, or remove it anytime.
          </p>
          {interested.length === 0 ? (
            <p className="shelf-empty-note">
              No {category === 'podcast' ? 'podcasts' : 'games'} on your Future list yet — click <strong>Interested In</strong> on any recommendation card to save it here.
            </p>
          ) : (
            <ul className="shelf-list">
              {interested.map((item) => renderFutureRow(item))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
};
