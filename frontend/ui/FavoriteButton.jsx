import { uiText } from './uiText';
import React from 'react';
import { Text, View } from 'react-native';
import { DropdownItem } from './DropdownMenu';
import { Icon } from './Icon';
import { Spinner } from './Spinner';
import { actionIcons } from './actionIcons';

// One meaning for "favorite" wherever it appears: a filled heart means favorited, an outline means not.
// The rating popup draws it as a labelled row (FavoriteButton) and the person page as a quick action
// (favoriteAction); both take the same state, the same icons and the same labels, and the colour comes from
// the theme's `favorite` token rather than a literal.
export const favoriteLabels = {
  favorite: uiText('Add to favorites'),
  unfavorite: uiText('Remove from favorites'),
  favoriteRow: uiText('Favorite'),
};

export function favoriteLabel(favorited, labels) {
  const text = { ...favoriteLabels, ...labels };
  return favorited ? text.unfavorite : text.favorite;
}

export function favoriteColor(palette = {}) {
  return palette.favorite || palette.danger || palette.accent;
}

// The person page's quick action for the same state. A write in flight disables it, so a second press
// cannot send a second request.
export function favoriteAction({ favorited = false, labels, pending = false, disabled = false, onToggle }) {
  return {
    key: 'favorite', label: favoriteLabel(favorited, labels), icon: favorited ? 'heartFilled' : 'heart',
    active: favorited, disabled: disabled || pending, onPress: () => onToggle?.(!favorited),
  };
}

// The labelled row under the rating stars: favoriting and rating are separate choices, so it has its own
// line and never reads as part of the score.
export function FavoriteButton({ favorited = false, onToggle, labels, palette, pending = false, disabled = false, error = '' }) {
  const text = { ...favoriteLabels, ...labels };
  const color = favorited ? favoriteColor(palette) : palette.textSecondary;
  return <View>
    <DropdownItem accessibilityRole="checkbox" label={text.favoriteRow} checked={favorited} palette={palette}
      disabled={disabled || pending} onPress={() => onToggle?.(!favorited)}
      icon={pending ? <Spinner size={16} color={palette.textSecondary} />
        : <Icon spec={favorited ? actionIcons.heartFilled : actionIcons.heart} color={color} size={18} />} />
    {error ? <Text accessibilityLiveRegion="polite" style={{ color: palette.danger, fontSize: 12, paddingHorizontal: 12, paddingBottom: 6 }}>{error}</Text> : null}
  </View>;
}
