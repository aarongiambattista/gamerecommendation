import React, { useState } from 'react';
import { DISLIKED_TILE_COLOR, getInitials } from '../constants';

interface CoverTileProps {
  title: string;
  coverUrl?: string;
  tileColor: string;
  disliked?: boolean;
  variant?: 'thumb' | 'card';
}

export const CoverTile: React.FC<CoverTileProps> = ({
  title,
  coverUrl,
  tileColor,
  disliked = false,
  variant = 'thumb',
}) => {
  const [imgFailed, setImgFailed] = useState(false);
  const bgColor = disliked ? DISLIKED_TILE_COLOR : tileColor;
  const initials = getInitials(title);
  const showImage = Boolean(coverUrl && !imgFailed);

  return (
    <div
      className={`cover-tile cover-tile--${variant}${disliked ? ' cover-tile--disliked' : ''}`}
      style={{ backgroundColor: bgColor }}
    >
      {showImage ? (
        <img
          src={coverUrl}
          alt=""
          loading="lazy"
          onError={() => setImgFailed(true)}
          className="cover-tile__img"
        />
      ) : (
        <span className="cover-tile__initials" aria-hidden="true">
          {initials}
        </span>
      )}
    </div>
  );
};
