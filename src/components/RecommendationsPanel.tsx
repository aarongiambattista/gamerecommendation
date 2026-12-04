import React from 'react';
import type { CatalogGame, GameCategory, Recommendation } from '../types';
import { formatRatingBadge } from '../utils/recommend';
import { CoverTile } from './CoverTile';
import { BookmarkIcon, CheckIcon, DashIcon, SkipIcon, SyncIcon, TuneDownIcon } from './Icons';

interface RecommendationsPanelProps {
  category: GameCategory;
  activeGenreLabel?: string | null;
  hasLikedGames: boolean;
  recommendations: Recommendation[];
  starterPicks: CatalogGame[];
  skippedCount: number;
  dampenedCount: number;
  onLike: (game: CatalogGame) => void;
  onDislike: (game: CatalogGame) => void;
  onInterested: (game: CatalogGame, recNote: string) => void;
  onLessLikeThis: (game: CatalogGame, sharedTags: string[]) => void;
  onSkip: (game: CatalogGame) => void;
  onShowNewRecommendations: () => void;
  onClearSkipped: () => void;
}

export const RecommendationsPanel: React.FC<RecommendationsPanelProps> = ({
  category,
  activeGenreLabel,
  hasLikedGames,
  recommendations,
  starterPicks,
  skippedCount,
  dampenedCount,
  onLike,
  onDislike,
  onInterested,
  onLessLikeThis,
  onSkip,
  onShowNewRecommendations,
  onClearSkipped,
}) => {
  const hasActiveFilters = skippedCount > 0 || dampenedCount > 0;

  return (
    <section className="recs-section" aria-labelledby="recs-heading">
      <div className="recs-section__header">
        <h2 id="recs-heading" className="section-h2">
          {activeGenreLabel ? `Recommended ${activeGenreLabel}` : 'Recommended for you'}
        </h2>

        {(hasLikedGames || hasActiveFilters) && (
          <div className="recs-header-controls">
            {hasLikedGames && recommendations.length > 0 && (
              <button
                type="button"
                className="btn btn--secondary btn--compact recs-refresh-btn"
                onClick={onShowNewRecommendations}
              >
                <SyncIcon size={15} />
                <span>Show me new recommendations</span>
              </button>
            )}
            {hasActiveFilters && (
              <button
                type="button"
                className="text-link-btn"
                onClick={onClearSkipped}
              >
                Reset skipped{skippedCount > 0 ? ` (${skippedCount})` : ''}
              </button>
            )}
          </div>
        )}
      </div>

      {!hasLikedGames ? (
        <div className="card empty-state-card">
          <h3 className="empty-state-card__title">
            Add a few {category === 'podcast' ? 'podcasts' : 'games'} you like to get started
          </h3>
          <p className="muted-copy">
            {category === 'board'
              ? 'Search on the left or pick a classic below to see tailored tabletop recommendations.'
              : category === 'podcast'
                ? 'Search on the left or pick a favorite show below to see tailored podcast recommendations.'
                : 'Import your public Steam library or pick a favorite below to generate recommendations.'}
          </p>
          <div className="starter-picks">
            <span className="starter-picks__label">Quick add to Liked:</span>
            <div className="starter-picks__chips">
              {starterPicks.map((game) => (
                <button
                  key={game.id}
                  type="button"
                  className="btn btn--secondary btn--compact"
                  onClick={() => onLike(game)}
                >
                  <CheckIcon size={15} />
                  <span>{game.title}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : recommendations.length === 0 ? (
        <div className="card empty-state-card">
          <h3 className="empty-state-card__title">
            No more matching {category === 'podcast' ? 'podcasts' : 'games'} left
          </h3>
          <p className="muted-copy">
            Every matching {category === 'podcast' ? 'podcast' : 'game'} in our catalog is already on your shelf or discarded. Reset skipped items below to bring fresh picks back.
          </p>
          {hasActiveFilters && (
            <button
              type="button"
              className="btn btn--primary"
              onClick={onClearSkipped}
            >
              <SyncIcon size={15} />
              <span>Show me new recommendations</span>
            </button>
          )}
        </div>
      ) : (
        <div className="recs-grid">
          {recommendations.map(({ game, fitLabel, reason, sharedTags }) => {
            const ratingBadge = formatRatingBadge(game);
            return (
              <article key={game.id} className="card rec-card">
                <div className="rec-card__top">
                  <CoverTile
                    title={game.title}
                    coverUrl={game.coverUrl}
                    tileColor={game.tileColor}
                    variant="card"
                  />
                  <div className="rec-card__badges">
                    {ratingBadge && <span className="rating-badge">{ratingBadge}</span>}
                    <span
                      className={`fit-badge fit-badge--${fitLabel
                        .toLowerCase()
                        .replace(/\s+/g, '-')}`}
                    >
                      {fitLabel}
                    </span>
                  </div>
                </div>

              <div className="rec-card__content">
                <h3 className="rec-card__title">{game.title}</h3>
                <p className="rec-card__meta">{game.meta}</p>

                <ul className="tag-list" aria-label="Game tags">
                  {(sharedTags.length > 0 ? sharedTags : game.tags.slice(0, 3)).map((tag) => (
                    <li key={tag} className="tag-chip">
                      {tag}
                    </li>
                  ))}
                </ul>

                <p className="rec-card__reason">{reason}</p>
              </div>

              <div className="rec-card__actions">
                <button
                  type="button"
                  className="btn btn--primary rec-card__btn rec-card__btn--full"
                  onClick={() => onLike(game)}
                >
                  <CheckIcon size={15} />
                  <span>I Liked This</span>
                </button>
                <button
                  type="button"
                  className="btn btn--secondary rec-card__btn"
                  onClick={() => onInterested(game, `${fitLabel} · ${reason}`)}
                >
                  <BookmarkIcon size={15} />
                  <span>Interested In</span>
                </button>
                <button
                  type="button"
                  className="btn btn--secondary rec-card__btn"
                  onClick={() => onDislike(game)}
                >
                  <DashIcon size={15} />
                  <span>Not for me</span>
                </button>
                <button
                  type="button"
                  className="btn btn--secondary rec-card__btn"
                  onClick={() => onLessLikeThis(game, sharedTags)}
                  title="Recommend fewer games in this genre and shuffle new picks in"
                >
                  <TuneDownIcon size={15} />
                  <span>Less like this</span>
                </button>
                <button
                  type="button"
                  className="btn btn--secondary rec-card__btn"
                  onClick={() => onSkip(game)}
                >
                  <SkipIcon size={15} />
                  <span>Skip</span>
                </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
};
