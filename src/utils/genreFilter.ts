import type { CatalogGame, GameCategory, ShelfItem } from '../types';
import { canonicalTag } from './recommend';

export interface GenreGroupDef {
  id: string;
  label: string;
  matchKeys: string[];
}

const VIDEO_GENRE_GROUPS: GenreGroupDef[] = [
  {
    id: 'rpg',
    label: 'RPG',
    matchKeys: [
      'rpg',
      'jrpg',
      'crpg',
      'action rpg',
      'tactical rpg',
      'party-based rpg',
      'role-playing (rpg)',
      'mmorpg',
      'dungeon crawler',
    ],
  },
  {
    id: 'roguelike',
    label: 'Roguelike & Deckbuilder',
    matchKeys: [
      'roguelike',
      'roguelite',
      'roguelike deckbuilder',
      'action roguelike',
      'deckbuilding',
      'card battler',
      'traditional roguelike',
      'card game',
    ],
  },
  {
    id: 'strategy',
    label: 'Strategy & Tactics',
    matchKeys: [
      'strategy',
      'turn-based',
      'turn-based strategy',
      'tactical',
      'rts',
      'grand strategy',
      '4x',
      'tower defense',
      'city builder',
      'colony sim',
      'wargame',
    ],
  },
  {
    id: 'action-adventure',
    label: 'Action & Open World',
    matchKeys: [
      'action adventure',
      'open world',
      'hack and slash',
      'character action game',
      "beat 'em up",
      'spectacle fighter',
      'stealth',
    ],
  },
  {
    id: 'shooter',
    label: 'Shooter (FPS / TPS)',
    matchKeys: [
      'fps',
      'shooter',
      'third-person shooter',
      'boomer shooter',
      'looter shooter',
      'hero shooter',
      'tactical shooter',
      'twin stick shooter',
      'shoot \'em up',
    ],
  },
  {
    id: 'platformer',
    label: 'Platformer & Metroidvania',
    matchKeys: [
      'platformer',
      'metroidvania',
      '2d platformer',
      '3d platformer',
      'precision platformer',
    ],
  },
  {
    id: 'soulslike',
    label: 'Soulslike',
    matchKeys: ['soulslike', 'souls-like'],
  },
  {
    id: 'simulation',
    label: 'Simulation & Management',
    matchKeys: [
      'simulation',
      'management',
      'building',
      'base building',
      'farming sim',
      'life sim',
      'automation',
      'economy',
      'sandbox',
    ],
  },
  {
    id: 'survival',
    label: 'Survival & Crafting',
    matchKeys: ['survival', 'open world survival craft', 'crafting'],
  },
  {
    id: 'narrative',
    label: 'Story, Detective & Mystery',
    matchKeys: [
      'story rich',
      'narrative',
      'visual novel',
      'interactive fiction',
      'choices matter',
      'detective',
      'mystery',
      'point & click',
    ],
  },
  {
    id: 'puzzle',
    label: 'Puzzle',
    matchKeys: ['puzzle', 'logic', 'puzzle-platformer'],
  },
  {
    id: 'horror',
    label: 'Horror',
    matchKeys: ['horror', 'survival horror', 'psychological horror', 'lovecraftian'],
  },
  {
    id: 'coop',
    label: 'Co-op & Multiplayer',
    matchKeys: ['online co-op', 'local co-op', 'pvp', 'mmo', 'co-op'],
  },
  {
    id: 'sports-racing',
    label: 'Sports, Racing & Fighting',
    matchKeys: ['sports', 'racing', 'driving', 'fighting'],
  },
];

const BOARD_GENRE_GROUPS: GenreGroupDef[] = [
  {
    id: 'card-games-all',
    label: 'Card Games (All)',
    matchKeys: [
      'card game',
      'tcg / collectible card game',
      'living card game (lcg)',
      'traditional card game',
      'trick-taking',
      'climbing & shedding',
      'rummy & meld-making',
      'small-box card game',
      'deck construction',
    ],
  },
  {
    id: 'trick-taking',
    label: 'Trick-Taking & Climbing Card Games',
    matchKeys: ['trick-taking', 'climbing & shedding'],
  },
  {
    id: 'tcg-lcg',
    label: 'TCG, CCG & Living Card Games',
    matchKeys: ['tcg / collectible card game', 'living card game (lcg)', 'deck construction', 'collectible components'],
  },
  {
    id: 'traditional-cards',
    label: 'Classic & Traditional Card Games',
    matchKeys: ['traditional card game', 'rummy & meld-making', 'partnership'],
  },
  {
    id: 'engine-building',
    label: 'Engine & Tableau Building',
    matchKeys: ['engine building', 'tableau building', 'tech trees / tech tracks'],
  },
  {
    id: 'deck-building',
    label: 'Deck & Bag Building',
    matchKeys: ['deck building', 'deck, bag, and pool building', 'bag building'],
  },
  {
    id: 'worker-placement',
    label: 'Worker Placement',
    matchKeys: ['worker placement'],
  },
  {
    id: 'drafting-tile',
    label: 'Card Drafting & Tile Placement',
    matchKeys: ['card drafting', 'open drafting', 'tile placement', 'pattern building', 'set collection'],
  },
  {
    id: 'cooperative',
    label: 'Cooperative & Campaign',
    matchKeys: ['cooperative', 'campaign', 'solo friendly'],
  },
  {
    id: 'economic-euro',
    label: 'Economic & Eurogame',
    matchKeys: ['economic', 'eurogame', 'network building', 'auction / bidding', 'trading', 'market'],
  },
  {
    id: 'area-control',
    label: 'Area Control & Wargames',
    matchKeys: ['area control', 'wargame', 'tactical movement', 'hex grid'],
  },
  {
    id: 'party-deduction',
    label: 'Party & Social Deduction',
    matchKeys: ['party game', 'social deduction', 'bluffing', 'deduction', 'word game', 'trivia'],
  },
  {
    id: 'duel',
    label: 'Two-Player Duel',
    matchKeys: ['two-player duel'],
  },
  {
    id: 'dice-push',
    label: 'Dice & Roll-and-Write',
    matchKeys: ['dice rolling', 'push your luck', 'roll & write'],
  },
];

const PODCAST_GENRE_GROUPS: GenreGroupDef[] = [
  {
    id: 'audible-originals',
    label: 'Audible Originals & Series',
    matchKeys: ['audible original'],
  },
  {
    id: 'history',
    label: 'History',
    matchKeys: [
      'history',
      'world history',
      'ancient history',
      'military history',
      'american history',
      'medieval history',
      'longform history',
      'political history',
      'serialized history',
      'biography',
    ],
  },
  {
    id: 'true-crime',
    label: 'True Crime & Investigative',
    matchKeys: [
      'true crime',
      'investigative journalism',
      'mystery',
      'cold cases',
      'scams & fraud',
      'serialized documentary',
    ],
  },
  {
    id: 'technology',
    label: 'Technology, Coding & AI',
    matchKeys: [
      'technology',
      'artificial intelligence',
      'software engineering',
      'cybersecurity',
      'tech news',
      'tech history',
    ],
  },
  {
    id: 'business',
    label: 'Business, Startups & Finance',
    matchKeys: [
      'business',
      'economics',
      'economics & business',
      'startups & venture',
      'personal finance',
      'investing',
      'entrepreneurship',
    ],
  },
  {
    id: 'science',
    label: 'Science, Psychology & Health',
    matchKeys: [
      'science',
      'physics & space',
      'biology & nature',
      'neuroscience',
      'psychology',
      'philosophy',
      'mental health',
      'health & longevity',
      'health & fitness',
    ],
  },
  {
    id: 'comedy',
    label: 'Comedy',
    matchKeys: [
      'comedy',
      'celebrity interviews',
      'improv comedy',
      'stand-up & comedians',
      'trivia & panel show',
    ],
  },
  {
    id: 'storytelling',
    label: 'Storytelling & Documentary',
    matchKeys: [
      'storytelling',
      'documentary',
      'public radio',
      'human interest',
      'society & culture',
      'design & architecture',
    ],
  },
  {
    id: 'film-arts',
    label: 'Movies, TV, Music & Books',
    matchKeys: [
      'movies & film',
      'tv & film',
      'tv & recap',
      'pop culture',
      'music',
      'music history',
      'books & literature',
      'arts',
    ],
  },
  {
    id: 'gaming-tabletop',
    label: 'Video Games, Board Games & D&D',
    matchKeys: [
      'video games',
      'gaming',
      'retro & indie games',
      'board games',
      'tabletop',
      'actual play & rpg',
      'leisure',
    ],
  },
  {
    id: 'fiction',
    label: 'Fiction & Audio Drama',
    matchKeys: [
      'audio drama',
      'fiction',
      'science fiction',
      'horror & supernatural',
      'fantasy fiction',
      'mythology & folklore',
    ],
  },
  {
    id: 'news-politics',
    label: 'News, Politics & Law',
    matchKeys: ['news', 'daily news', 'politics', 'geopolitics', 'world news', 'law & legal', 'government'],
  },
  {
    id: 'sports',
    label: 'Sports',
    matchKeys: ['sports', 'nfl & football', 'nba & basketball', 'baseball', 'soccer', 'motorsport & f1'],
  },
];

export function getGenreGroupsForCategory(category: GameCategory): GenreGroupDef[] {
  if (category === 'board') return BOARD_GENRE_GROUPS;
  if (category === 'podcast') return PODCAST_GENRE_GROUPS;
  return VIDEO_GENRE_GROUPS;
}

export function normalizeLookupTitle(title: string): string {
  return title.toLowerCase().replace(/[^a-z0-9]/g, '');
}

export function buildCatalogLookup(catalog: CatalogGame[]) {
  const byId = new Map<string, CatalogGame>();
  const byAppId = new Map<number, CatalogGame>();
  const byNormTitle = new Map<string, CatalogGame>();
  for (const g of catalog) {
    byId.set(g.id, g);
    if (g.appId) byAppId.set(g.appId, g);
    byNormTitle.set(normalizeLookupTitle(g.title), g);
  }
  return { byId, byAppId, byNormTitle };
}

export function getEffectiveTags(
  item: { id: string; title: string; appId?: number; tags: string[] },
  lookup: ReturnType<typeof buildCatalogLookup>
): string[] {
  const match =
    lookup.byId.get(item.id) ||
    (item.appId ? lookup.byAppId.get(item.appId) : undefined) ||
    lookup.byNormTitle.get(normalizeLookupTitle(item.title));
  if (!match) return item.tags;
  return item.tags.length >= match.tags.length ? item.tags : match.tags;
}

export function tagsMatchGroup(rawTags: string[], group: GenreGroupDef): boolean {
  const keySet = new Set(group.matchKeys.map(canonicalTag));
  for (const raw of rawTags) {
    const ct = canonicalTag(raw);
    if (keySet.has(ct)) return true;
    // Also catch clean substring RPG / Roguelike / History variants
    if (group.id === 'rpg' && /\brpg\b/.test(ct)) return true;
    if (group.id === 'roguelike' && /rogue|deckbuild/.test(ct)) return true;
    if (group.id === 'strategy' && /strateg|tactic/.test(ct)) return true;
    if (group.id === 'shooter' && /shooter|\bfps\b/.test(ct)) return true;
    if (group.id === 'history' && /histor/.test(ct)) return true;
    if (group.id === 'true-crime' && /crime|investig/.test(ct)) return true;
  }
  return false;
}

export function filterShelfItemsByGenre(
  items: ShelfItem[],
  group: GenreGroupDef | null,
  lookup: ReturnType<typeof buildCatalogLookup>
): ShelfItem[] {
  if (!group) return items;
  return items.filter((item) => tagsMatchGroup(getEffectiveTags(item, lookup), group));
}
