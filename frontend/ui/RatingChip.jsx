import React, { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { RatingStars } from './RatingStars';
import { FavoriteButton, favoriteColor, favoriteLabel } from './FavoriteButton';
import { IconButton } from './IconButton';
import { actionIcons } from './actionIcons';

const fallbackPalette = {
  lit: '#facc15',
  unlit: '#4b5563',
  cardUnlit: '#a1a1aa',
  muted: '#a1a1aa',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  surface: '#27272a',
  border: '#3f3f46',
  chipBackground: 'rgba(245, 158, 11, 0.07)',
  chipBorder: 'rgba(251, 191, 36, 0.18)',
  chipHoverBackground: 'rgba(245, 158, 11, 0.11)',
  chipHoverBorder: 'rgba(252, 211, 77, 0.28)',
  starBadgeBackground: 'rgba(245, 158, 11, 0.14)',
  starBadgeBorder: 'rgba(251, 191, 36, 0.28)',
  cardBackground: 'rgba(251, 191, 36, 0.10)',
  cardBorder: 'rgba(251, 191, 36, 0.26)',
  compactUnratedBorder: 'rgba(156, 163, 175, 0.28)',
  compactUnratedBackground: 'rgba(107, 114, 128, 0.14)',
  compactUnratedHoverBackground: 'rgba(107, 114, 128, 0.20)',
  compactRatedBorder: 'rgba(251, 191, 36, 0.28)',
  compactRatedBackground: 'rgba(245, 158, 11, 0.14)',
  compactRatedHoverBackground: 'rgba(245, 158, 11, 0.20)',
  compactValue: '#fcd34d',
  compactFontSize: 12,
  compactIconSize: 14,
  favorite: '#fb7185',
  textMuted: '#a1a1aa',
  surfaceMuted: '#3f3f46',
  overlay: 'rgba(0, 0, 0, 0.5)',
  danger: '#f87171',
  focusStyle: {},
  fontSize: 14,
  chipHeight: 32,
  starBadgeSize: 32,
  iconSize: 16,
  paddingRight: 12,
  gap: 8,
  popupWidth: 250,
  popupRadius: 8,
  popupPadding: 12,
};

const defaultLabels = {
  yourScore: 'Your score',
  derivedRating: 'Derived rating',
  editRating: 'Edit rating',
  addRating: 'Add rating',
  rate: 'Rate',
  derived: 'Derived',
  yourRating: 'Your rating',
  close: 'Close',
  prompt: 'Rate this item',
  favorite: 'Add to favorites',
  unfavorite: 'Remove from favorites',
  favoriteRow: 'Favorite',
};

/**
 * The personal score chip and its rating popup.
 *
 * Presentation only: the caller owns the write, the popup anchor and the
 * platform theme. Selecting the current star again clears the score.
 */
export function RatingChip({
  value = null,
  scaleMax = 10,
  displayValue = null,
  cardDisplayValue = null,
  derived = null,
  layout = 'pill',
  labels,
  renderStar,
  onSelect,
  palette,
  open = false,
  onOpenChange,
  anchor = null,
  // A custom rating scale: the chip opens the criteria sheet instead of the star popup.
  scale = null,
  onOpenSheet,
  favorited = false,
  onFavoriteToggle,
  favoritePending = false,
  favoriteError = '',
}) {
  const [showCoverage, setShowCoverage] = useState(false);
  const colors = { ...fallbackPalette, ...palette };
  const text = { ...defaultLabels, ...labels };
  const rated = value !== null && value !== undefined;
  const hasDerived = Boolean(derived && derived.score !== null && derived.score !== undefined);
  const shown = displayValue ?? (rated ? String(value) : null);
  const cardShown = cardDisplayValue ?? shown;
  const star = (lit, size = 20) => renderStar?.(lit, size);
  const close = () => onOpenChange?.(false);
  const choose = score => {
    onSelect?.(score);
    close();
  };

  const toggle = () => (scale ? onOpenSheet?.() : onOpenChange?.(!open));

  // Favoriting is independent of the score: it has its own labelled row under the stars, keeps the popup
  // open and never writes a rating, so it works for an unrated item and on every scale.
  const popup = <DropdownMenu open={open} onClose={close} palette={colors} closeLabel={text.close}
    anchor={anchor ? { x: anchor.left, y: anchor.top, width: 0, height: 0 } : null} align="start"
    preferredWidth={colors.popupWidth} estimatedHeight={onFavoriteToggle ? 120 : 64}>
    <View style={{ padding: colors.popupPadding }}>
      <RatingStars scaleMax={scaleMax} value={value} label={text.rate}
        renderStar={renderStar} onSelect={choose} palette={colors} />
    </View>
    {onFavoriteToggle ? <>
      <DropdownSeparator palette={colors} />
      <FavoriteButton favorited={favorited} onToggle={onFavoriteToggle} labels={text} palette={colors}
        pending={favoritePending} error={favoriteError} />
    </> : null}
  </DropdownMenu>;

  if (layout === 'compact') {
    return <View style={styles.root}>
      <Pressable accessibilityRole="button"
        accessibilityLabel={rated ? `${text.yourScore}: ${shown}` : text.addRating}
        accessibilityHint={rated ? text.editRating : text.addRating}
        title={text.rateTitle || text.rate}
        onPress={toggle}
        style={({ hovered, pressed, focused }) => [styles.compactButton, {
          width: colors.starBadgeSize,
          height: colors.starBadgeSize,
          borderRadius: colors.starBadgeSize / 2,
          borderColor: rated ? colors.compactRatedBorder : colors.compactUnratedBorder,
          backgroundColor: hovered || pressed
            ? rated ? colors.compactRatedHoverBackground : colors.compactUnratedHoverBackground
            : rated ? colors.compactRatedBackground : colors.compactUnratedBackground,
        }, focused && colors.focusStyle]}>
        {rated
          ? <Text style={[styles.compactValue, { color: colors.compactValue, fontSize: colors.compactFontSize }]}>{shown}</Text>
          : <View style={{ color: colors.textSecondary }}>{star(false, colors.compactIconSize)}</View>}
      </Pressable>
      {popup}
    </View>;
  }

  if (layout === 'card') {
    return <View style={styles.root}>
      <View style={[styles.card, {
        height: colors.cardHeight || 93.75,
        borderColor: colors.cardBorder,
        backgroundColor: colors.cardBackground,
        borderRadius: colors.popupRadius + 4,
        // The stacked scale chip is centred; the star-row card keeps its slightly top-heavy padding.
        paddingTop: scale ? colors.popupPadding : colors.popupPadding + 2,
        paddingBottom: scale ? colors.popupPadding : colors.popupPadding - 2,
        paddingHorizontal: colors.popupPadding,
      }]}>
        {rated
          ? <Pressable accessibilityRole="button" accessibilityLabel={`${text.yourScore}: ${cardShown}`}
            onPress={toggle}
            style={({ hovered, pressed, focused }) => [styles.cardButton, (hovered || pressed) && styles.cardButtonActive, focused && colors.focusStyle]}>
            <View style={[styles.starBadge, {
              width: colors.starBadgeSize,
              height: colors.starBadgeSize,
              borderRadius: colors.starBadgeSize / 2,
              borderColor: colors.starBadgeBorder,
              backgroundColor: colors.starBadgeBackground,
            }]}>{star(true, colors.iconSize)}</View>
            {scale ? <View style={styles.stackText}>
              <Text style={[styles.stackValue, { color: colors.text }]}>{cardShown}</Text>
              <Text numberOfLines={1} style={[styles.stackLabel, { color: colors.textSecondary }]}>{text.yourRating}</Text>
            </View> : <>
              <Text style={[styles.cardValue, { color: colors.text }]}>{cardShown}</Text>
              <Text numberOfLines={1} style={[styles.cardMeta, { color: colors.textSecondary }]}>
                {hasDerived ? `${text.derived} ${derived.score} · ${derived.coverage}` : text.yourRating}
              </Text>
            </>}
          </Pressable>
          : scale ? <Pressable accessibilityRole="button" accessibilityLabel={text.addRating} onPress={toggle}>
            <Text numberOfLines={1} style={[styles.cardPrompt, { color: colors.textSecondary }]}>{text.prompt}</Text>
          </Pressable>
          : <>
            <Text numberOfLines={1} style={[styles.cardPrompt, { color: colors.textSecondary }]}>
              {hasDerived ? `${text.derived} ${derived.score} · ${derived.coverage}` : text.prompt}
            </Text>
            <RatingStars scaleMax={scaleMax} value={value} label={text.rate}
              renderStar={lit => renderStar?.(lit, 20)}
              onSelect={score => onSelect?.(score)}
              palette={{ ...colors, unlit: colors.cardUnlit || colors.unlit }}
              showLabels={false} />
          </>}
        {/* An unrated card has no popup to open, so Favorite keeps its own small button on the card. */}
        {onFavoriteToggle && !rated ? <View style={styles.cardFavorite}>
          <IconButton icon={favorited ? actionIcons.heartFilled : actionIcons.heart}
            label={favoriteLabel(favorited, text)} size={28} busy={favoritePending}
            disabled={favoritePending} onPress={() => onFavoriteToggle(!favorited)}
            palette={{ ...colors, surface: 'transparent', surfaceHover: colors.cardBorder,
              text: favorited ? favoriteColor(colors) : colors.textSecondary }} />
        </View> : null}
      </View>
      {popup}
    </View>;
  }

  const coverageVisible = showCoverage;
  return <View style={styles.root}>
    <Pressable accessibilityRole="button"
      accessibilityLabel={rated
        ? hasDerived ? `${text.yourScore}: ${shown}. ${text.derivedRating}: ${derived.score}, ${derived.coverage}` : `${text.yourScore}: ${shown}`
        : hasDerived ? `${text.derivedRating}: ${derived.score}, ${derived.coverage}` : text.addRating}
      accessibilityHint={rated ? text.editRating : text.addRating}
      onPress={toggle}
      onHoverIn={() => hasDerived && rated && setShowCoverage(true)}
      onHoverOut={() => setShowCoverage(false)}
      onFocus={() => hasDerived && rated && setShowCoverage(true)}
      onBlur={() => setShowCoverage(false)}
      style={({ hovered, pressed, focused }) => [styles.chip, {
        height: colors.chipHeight,
        paddingRight: colors.paddingRight,
        gap: colors.gap,
        borderColor: hovered || pressed ? colors.chipHoverBorder : colors.chipBorder,
        backgroundColor: hovered || pressed ? colors.chipHoverBackground : colors.chipBackground,
      }, focused && colors.focusStyle]}>
      <View style={[styles.starBadge, {
        width: colors.starBadgeSize,
        height: colors.starBadgeSize,
        borderRadius: colors.starBadgeSize / 2,
        borderColor: colors.starBadgeBorder,
        backgroundColor: colors.starBadgeBackground,
      }]}>{star(true, colors.iconSize)}</View>
      {hasDerived
        ? (rated
          ? <>
            <Text style={[styles.value, { color: colors.text, fontSize: colors.fontSize }]}>{shown}</Text>
            <Text style={[styles.divider, { color: colors.muted, fontSize: colors.fontSize }]}>|</Text>
            <Text style={[styles.derived, { color: colors.textSecondary, fontSize: colors.fontSize }]}>{derived.score}</Text>
            {coverageVisible
              ? <Text numberOfLines={1} style={[styles.coverage, { color: colors.textSecondary, fontSize: colors.fontSize }]}>· {derived.coverage}</Text>
              : null}
          </>
          : <>
            <Text style={[styles.value, { color: colors.text, fontSize: colors.fontSize }]}>{derived.score}</Text>
            <Text style={[styles.divider, { color: colors.muted, fontSize: colors.fontSize }]}>|</Text>
            <Text numberOfLines={1} style={[styles.derived, { color: colors.textSecondary, fontSize: colors.fontSize }]}>{derived.coverage}</Text>
          </>)
        : <>
          {rated
            ? <>
              <Text style={[styles.value, { color: colors.text, fontSize: colors.fontSize }]}>{shown}</Text>
              <Text style={[styles.divider, { color: colors.muted, fontSize: colors.fontSize }]}>|</Text>
            </>
            : null}
          <Text style={[styles.action, { color: colors.textSecondary, fontSize: colors.fontSize }]}>
            {rated ? text.editRating : text.addRating}
          </Text>
        </>}
    </Pressable>
    {popup}
  </View>;
}

const styles = StyleSheet.create({
  root: { alignSelf: 'flex-start', minWidth: 0 },
  chip: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    minWidth: 0,
    overflow: 'hidden',
    borderWidth: 1,
    borderRadius: 9999,
  },
  starBadge: { alignItems: 'center', justifyContent: 'center', flexShrink: 0, borderWidth: 1 },
  value: { fontWeight: '600' },
  divider: {},
  derived: { fontWeight: '500' },
  coverage: { fontWeight: '500' },
  action: { fontWeight: '500' },
  card: { width: '100%', justifyContent: 'center', gap: 6.4, borderWidth: 1 },
  // The score cards' two lines: 18 semibold over 12.
  cardPrompt: { fontSize: 18, fontWeight: '600', lineHeight: 24 },
  cardFavorite: { position: 'absolute', top: 6, right: 6 },
  cardButton: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  cardButtonActive: {},
  cardValue: { fontSize: 18, lineHeight: 24, fontWeight: '600' },
  cardMeta: { flexShrink: 1, fontSize: 12, lineHeight: 20, fontWeight: '500' },
  compactButton: { alignItems: 'center', justifyContent: 'center', borderWidth: 1 },
  compactValue: { fontWeight: '700' },
  // Two rows like the provider score cards beside it: the value, then its label.
  stackText: { flexShrink: 1 },
  stackValue: { fontSize: 18, lineHeight: 24, fontWeight: '600' },
  stackLabel: { fontSize: 13, lineHeight: 18, fontWeight: '500' },
});
