export type GameCategory = 'board' | 'video' | 'podcast';

export type ActiveTab = GameCategory | 'profile';

export type ShelfStatus =
  | 'liked'
  | 'disliked'
  | 'interested'
  | 'neutral'
  | 'barely_played'
  | 'removed';

export type FitLabel = 'Strong match' | 'Good match' | 'Worth a look';

export interface CatalogGame {
  id: string;
  category: GameCategory;
  title: string;
  year: number;
  meta: string;
  tags: string[];
  platforms?: string[];
  coverUrl?: string;
  tileColor: string;
  bggWeight?: number;
  minPlayers?: number;
  maxPlayers?: number;
  playTimeAvg?: number;
  appId?: number;
  igdbId?: number;
  bggId?: number;
  ratingScore?: number;
  totalReviews?: number;
  positiveReviews?: number;
  qualityRank?: number;
}

export interface ShelfItem {
  id: string;
  title: string;
  meta: string;
  tags: string[];
  coverUrl?: string;
  tileColor: string;
  status: ShelfStatus;
  source: 'manual' | 'steam';
  playtimeHours?: number;
  appId?: number;
  manualOverride?: boolean;
  bggWeight?: number;
  minPlayers?: number;
  maxPlayers?: number;
  playTimeAvg?: number;
  recNote?: string;
}

export interface Recommendation {
  game: CatalogGame;
  score: number;
  fitLabel: FitLabel;
  reason: string;
  sharedTags: string[];
}

export interface SteamImportedEntry {
  appId: number;
  name: string;
  playtimeForeverMinutes: number;
  playtimeHours: number;
  coverUrl?: string;
  tags?: string[];
}

export interface SteamSyncMeta {
  steamInput: string;
  personaName: string;
  steamId64: string;
  importedCount: number;
  totalHours: number;
  lastSyncedAt: string;
}

export interface AuthUser {
  userId: number;
  email: string;
}

export interface CloudUserState {
  boardItems: ShelfItem[];
  videoItems: ShelfItem[];
  podcastItems?: ShelfItem[];
  steamMeta: SteamSyncMeta | null;
  savedRecommendations?: {
    board?: Recommendation[];
    video?: Recommendation[];
    podcast?: Recommendation[];
  };
}
