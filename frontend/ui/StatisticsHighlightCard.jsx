import React from 'react';
import { View } from 'react-native';
import { SHELF_CARD_WIDTHS } from './HomeShelves';
import { MediaCard } from './MediaCard';

// The one card of the Statistics rows (top cards, Highlights, Your Media Story),
// so their size, gap, label and outline cannot drift apart.
export const CARD_GAP = 12;

export function statisticsCardWidth(model, rowWidth) {
  return Math.min(model.highlightCardWidth || SHELF_CARD_WIDTHS.default, (rowWidth - CARD_GAP) / 2);
}

// `onOpen` replaces opening the title, for rows where a tap selects the card.
export function HighlightCard({ item, palette, onSelectHighlight, onOpen, highlighted, width,
  testID = 'stats-highlight-card' }) {
  const open = onOpen || (item.href && onSelectHighlight ? () => onSelectHighlight(item) : undefined);
  const subtitle = [item.metric, item.subtitle].filter(Boolean);
  const card = {
    shape: 'poster',
    mediaType: item.mediaType,
    image: { src: item.image, source: 'primary' },
    href: item.href,
    title: item.title,
    wrapTitle: true,
    recommend: !item.href,
    subtitleAlways: true,
    highlighted,
    lines: subtitle.length ? [{
      clamp: true, dormant: true, parts: subtitle.map(text => ({ text })),
      tooltip: subtitle.join(' · '),
    }] : [],
    cornerChips: [{ kind: 'text', position: 'top-left', text: item.label }],
  };
  return <View testID={testID} style={{ width }}>
    <MediaCard model={card} variant="grid" width={width} readOnly
      palette={{ ...palette, card: palette.surface }} onOpen={open} />
  </View>;
}
