// Threshold constants per Nextplay Build Spec §2
export const STEAM_AUTO_LIKE_HOURS = 10;
export const STEAM_BARELY_PLAYED_HOURS = 2;

// Disliked profile down-weight constant per Nextplay Build Spec §3
export const DISLIKE_PROFILE_WEIGHT = 0.45;

// High-contrast dark solid cover tile palette (all >= 8.5:1 with #FFFFFF)
export const COVER_TILE_PALETTE = [
  '#7C2D12',
  '#1E3A5F',
  '#14532D',
  '#312E81',
  '#581C87',
  '#78350F',
  '#134E4A',
  '#374151',
] as const;

export const DISLIKED_TILE_COLOR = '#6B6256'; // 5.75:1 contrast with #FFFFFF

export function pickTileColor(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i++) {
    hash = (hash * 31 + seed.charCodeAt(i)) | 0;
  }
  return COVER_TILE_PALETTE[Math.abs(hash) % COVER_TILE_PALETTE.length];
}

export function getInitials(title: string): string {
  const words = title
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .trim()
    .split(/\s+/)
    .filter((w) => !['the', 'of', 'a', 'an', 'and', 'to', 'in', 'on', 'at', 'for'].includes(w.toLowerCase()));
  const source = words.length > 0 ? words : title.trim().split(/\s+/);
  if (source.length === 1) {
    return source[0].slice(0, 2).toUpperCase();
  }
  return (source[0][0] + source[1][0]).toUpperCase();
}
