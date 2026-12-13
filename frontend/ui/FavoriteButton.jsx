import React from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';

// The favorite heart: outline when off, filled when on, one 44pt target, and a
// pressed state screen readers announce. The rating popup places it beside the
// stars; a person profile uses FAVORITE_COLOR and favoriteLabel in its action
// row so both read as the same control.
export const FAVORITE_COLOR = '#fb7185';

export const favoriteLabels = {
  favorite: 'Add to favorites',
  unfavorite: 'Remove from favorites',
};

export function favoriteLabel(favorited, labels) {
  const text = { ...favoriteLabels, ...labels };
  return favorited ? text.unfavorite : text.favorite;
}

export function FavoriteButton({ favorited = false, onToggle, labels, idleColor = '#d4d4d8', activeColor = FAVORITE_COLOR, focusStyle }) {
  return <Pressable accessibilityRole="button"
    accessibilityLabel={favoriteLabel(favorited, labels)}
    accessibilityState={{ selected: favorited }}
    aria-pressed={favorited}
    onPress={() => onToggle?.(!favorited)}
    style={({ hovered, focused }) => [styles.favorite, hovered && styles.favoriteHovered, focused && focusStyle]}>
    <Text accessible={false} style={[styles.favoriteGlyph, { color: favorited ? activeColor : idleColor }]}>
      {favorited ? '♥' : '♡'}
    </Text>
  </Pressable>;
}

const styles = StyleSheet.create({
  favorite: { minWidth: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center', borderRadius: 8 },
  favoriteHovered: { backgroundColor: 'rgba(251, 113, 133, 0.12)' },
  favoriteGlyph: { fontSize: 22, lineHeight: 26 },
});
