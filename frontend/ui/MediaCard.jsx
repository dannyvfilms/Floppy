import { Modal } from './Modal';
import React, { useEffect, useRef, useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';
import { ArtworkImage } from './ArtworkImage';
import { CardScrim } from './CardScrim';
import { Icon } from './Icon';
import { STATUS_ICON_SPECS } from './statusChipIcons';
import { MediaCardActionRow, MediaCardActions } from './MediaCardActions';
import { shouldRevealMediaCardActions, shouldShowMediaCardCorner, shouldShowMediaCardLine } from './mediaCardBehavior';
import { actionIcons } from './actionIcons';
import { getCardMenu } from './cardMenuHost';
import { buildCardMenu } from './cardMenu';
import { onArtwork, themePalette } from './themePalette';

const ASPECT = { poster: 2 / 3, square: 1, landscape: 16 / 9 };
const DEFAULT_PALETTE = themePalette([
  'card', 'text', 'textSecondary', 'textMuted', 'border', 'link', 'star', 'placeholder', 'overlay',
], {
  chipBackground: 'rgba(24, 24, 27, 0.92)',
  chipText: '#ffffff',
  progressTrack: 'rgba(24, 24, 27, 0.6)',
  progressFill: '#6366f1',
  progressPaused: 'rgba(99, 102, 241, 0.4)',
  actionText: '#ffffff',
  reorder: 'rgba(79, 70, 229, 0.95)',
  actionTones: {
    indigo: '#4f46e5',
    emerald: '#059669',
    amber: '#d97706',
    rose: '#e11d48',
  },
  local: {
    backgroundColor: 'rgba(245, 158, 11, 0.15)',
    borderColor: 'rgba(245, 158, 11, 0.3)',
    color: '#fde68a',
  },
  statusColors: {
    Completed: '#10b981',
    'In progress': '#6366f1',
    Paused: '#f97316',
    Planning: '#38bdf8',
    Dropped: '#ef4444',
  },
  rating: { lit: '#facc15', unlit: '#52525b', muted: '#a1a1aa', focusStyle: {} },
});

export function resolvePalette(palette) {
  return {
    ...DEFAULT_PALETTE,
    ...(palette || {}),
    local: { ...DEFAULT_PALETTE.local, ...(palette?.local || {}) },
    statusColors: { ...DEFAULT_PALETTE.statusColors, ...(palette?.statusColors || {}) },
    rating: { ...DEFAULT_PALETTE.rating, ...(palette?.rating || {}) },
  };
}

function Star({ size = 12, color }) {
  return <Text style={{ fontSize: size, color }}>★</Text>;
}

function Artwork({ model, palette, selection, onPress, onLongPress }) {
  const image = model.image || {};
  const squareFill = model.mediaType === 'podcast' && model.shape === 'poster' && image.src;
  const aspectRatio = Number(model.aspectRatio) || ASPECT[model.shape] || ASPECT.poster;
  const frame = <View style={[styles.artworkFrame, { aspectRatio }]}
    accessible={!onPress} accessibilityLabel={onPress ? undefined : model.title}>
    {squareFill ? <Image source={{ uri: image.src }} resizeMode="cover" blurRadius={40}
      accessible={false} style={[StyleSheet.absoluteFill, { transform: [{ scale: 1.4 }] }]} /> : null}
    <ArtworkImage src={image.src} fallback={image.fallback} title={model.title}
      source={image.source} variant="media-card" loading="lazy" decoding="sync"
      fallbackOnSmall={Boolean(model.video)} stale={Boolean(image.stale)}
      resizeMode={squareFill ? 'contain' : 'cover'}
      missingFit={model.video ? 'contain' : 'cover'}
      style={StyleSheet.absoluteFill} palette={squareFill ? { ...palette, placeholder: 'transparent' } : palette}>
      {selection?.active ? <Pressable accessibilityRole="checkbox"
        accessibilityLabel={selection.label || model.title}
        accessibilityState={{ checked: !!selection.selected }}
        onPress={event => { event.stopPropagation?.(); selection.toggle?.(); }}
        style={[styles.selection, {
          backgroundColor: selection.selected ? palette.link : 'rgba(0, 0, 0, 0.55)',
          borderColor: palette.chipText,
        }]}>
        {selection.selected ? <Text style={[styles.selectionCheck, { color: palette.chipText }]}>✓</Text> : null}
      </Pressable> : null}
    </ArtworkImage>
  </View>;

  if (selection?.active) {
    return <Pressable accessible={false} onPress={() => selection.toggle?.()}>{frame}</Pressable>;
  }
  if (!onPress) return frame;
  return <Pressable accessibilityRole="button" accessibilityLabel={model.title} onPress={onPress} onLongPress={onLongPress}>
    {frame}
  </Pressable>;
}

function MediaTypeChip({ chip, palette, selecting }) {
  const solid = chip.style === 'solid';
  const soft = chip.style === 'soft';
  const color = solid ? chip.contrast || palette.chipText : chip.color || palette.textSecondary;
  const backgroundColor = solid ? chip.color : soft && chip.color ? `${chip.color}38` : 'transparent';
  return <View style={[styles.chip, styles.statusChip, selecting && styles.statusChipSelecting, {
    backgroundColor,
    borderColor: chip.color || palette.border,
    borderWidth: solid ? 0 : 1,
  }]} accessible accessibilityLabel={chip.label}>
    <Text style={[styles.mediaChipText, { color }]}>{chip.label}</Text>
  </View>;
}

function StatusChip({ chip, palette, labels, selecting }) {
  if (!chip) return null;
  if (chip.kind === 'no-status') {
    return <View style={[styles.chip, styles.statusChip, selecting && styles.statusChipSelecting, { backgroundColor: palette.chipBackground }]}
      accessible accessibilityLabel={chip.label || labels.noStatus}>
      <Text style={[styles.chipText, { color: palette.chipText }]}>{chip.label || labels.noStatus}</Text>
    </View>;
  }
  if (chip.kind === 'event') {
    return <View style={[styles.chip, styles.statusChip, selecting && styles.statusChipSelecting, { backgroundColor: palette.chipBackground }]}
      accessible accessibilityLabel={chip.label}>
      <Icon spec={actionIcons.history} size={12} color={palette.chipText} />
      <Text style={[styles.chipText, { color: palette.chipText }]}>{chip.label}</Text>
    </View>;
  }
  // Native shows the icon only: there is no hover to name the places, as on touch web.
  if (chip.kind === 'collection') {
    return <View style={[styles.chip, styles.statusChip, selecting && styles.statusChipSelecting, { backgroundColor: palette.chipBackground }]}
      accessible accessibilityLabel={chip.label}>
      <Icon spec={chip.icon} size={16} color={palette.chipText} />
    </View>;
  }
  const status = chip.status || '';
  const color = palette.statusColors[status] || palette.accent || palette.link;
  return <View style={[styles.chip, styles.statusChip, selecting && styles.statusChipSelecting, { backgroundColor: palette.chipBackground }]}
    accessible accessibilityLabel={chip.label || status}>
    {STATUS_ICON_SPECS[status]
      ? <Icon spec={STATUS_ICON_SPECS[status]} color={color} size={16} />
      : chip.icon
        ? <Icon spec={chip.icon} color={color} size={16} />
        : <Text style={[styles.chipGlyph, { color }]}>•</Text>}
  </View>;
}
const CORNERS = { 'top-left': 'topLeft', 'top-right': 'topRight', 'bottom-left': 'bottomLeft', 'bottom-right': 'bottomRight' };

// `chip.position` places any chip in a corner; `chip.icon` draws an icon beside or instead of its
// text; `chip.action` makes it a button that runs that action (a watch toggle, for instance).
function cornerPosition(chip) {
  return styles[CORNERS[chip.position]] || (chip.kind === 'local-only'
    ? styles.bottomLeft
    : chip.kind === 'runtime' || chip.kind === 'collected' ? styles.bottomRight : styles.topRight);
}

export function CornerChip({ chip, palette, labels, onOpenLink, onAction, compact, overlay = false }) {
  const local = chip.kind === 'local-only' || chip.kind === 'collected';
  const position = cornerPosition(chip);
  const text = chip.kind === 'next-episode'
    ? `› ${compact ? (chip.compactText || labels.nextEpisodeCompact || 'Next') : chip.text}`
    : chip.kind === 'queue' ? `${chip.text} ›` : chip.text;
  const label = chip.kind === 'next-episode' ? labels.nextEpisode : chip.title || chip.text;
  const appearance = [styles.cornerChip, position, chip.icon && styles.cornerChipRow, overlay && styles.artworkOverlay, local ? {
    backgroundColor: palette.local.backgroundColor,
    borderColor: palette.local.borderColor,
    borderWidth: 1,
  } : { backgroundColor: overlay ? 'rgba(0, 0, 0, 0.6)' : palette.chipBackground }];
  const color = chip.color || (local ? palette.local.color : overlay ? '#ffffff' : palette.chipText);
  const content = <>
    {chip.icon ? <Icon spec={chip.icon} size={14} color={color} /> : null}
    {text ? <Text style={[styles.cornerText, { color }]} numberOfLines={1}>{text}</Text> : null}
  </>;
  if (chip.action && onAction) {
    return <Pressable accessibilityRole="button" accessibilityLabel={label}
      onPress={() => onAction(chip.action)} style={appearance}>{content}</Pressable>;
  }
  if (chip.href && onOpenLink) {
    return <Pressable accessibilityRole="link" accessibilityLabel={label}
      onPress={() => onOpenLink(chip.href)} style={appearance}>{content}</Pressable>;
  }
  return <View accessible accessibilityLabel={label} style={appearance}>{content}</View>;
}

function ProgressBar({ bar, palette }) {
  if (!bar || bar.percent == null) return null;
  const percent = Math.max(0, Math.min(100, bar.percent));
  return <View accessible accessibilityRole="progressbar" accessibilityLabel={`${Math.round(percent)}%`}
    accessibilityValue={{ min: 0, max: 100, now: Math.round(percent) }}
    style={[styles.progressTrack, { backgroundColor: palette.progressTrack }]}>
    <View style={[styles.progressFill, {
      width: `${percent}%`,
      backgroundColor: bar.paused ? palette.progressPaused : palette.progressFill,
    }]} />
  </View>;
}

function Line({ line, palette }) {
  const [expanded, setExpanded] = useState(false);
  if (!line || !line.parts?.length) return null;
  if (line.variant === 'provenance') {
    return <Text accessibilityLabel={line.tooltip} numberOfLines={1}
      style={[styles.provenance, { color: palette.textMuted }]}>{line.parts[0].text}</Text>;
  }
  // A `keep` part (a person's age) stays whole; the text before it shortens instead.
  if (line.parts.some(part => part.keep)) {
    return <View accessible accessibilityLabel={line.parts.map(part => part.text).join(', ')} style={styles.keepLine}>
      {line.parts.map((part, index) => <Text key={index} numberOfLines={1}
        style={[styles.line, { color: palette.textMuted, flexShrink: part.keep ? 0 : 1 }]}>{index ? ' · ' : ''}{part.text}</Text>)}
    </View>;
  }
  const plain = line.join === 'plain';
  // `expandable` lines (an episode's overview) show two lines and open on tap.
  const text = <Text accessibilityLabel={line.tooltip}
    numberOfLines={line.expandable ? (expanded ? undefined : 2) : (line.clamp ? 1 : undefined)}
    style={[styles.line, { color: palette.textMuted }]}>
    {line.parts.map((part, index) => {
      const separator = !plain && index > 0 ? ' · ' : '';
      const style = part.score
        ? { color: palette.star, fontWeight: '600' }
        : part.link ? { color: palette.link, fontWeight: '500' }
          : part.muted ? { color: palette.textMuted } : null;
      return <Text key={index} style={style}>{separator}{part.score ? <Text style={{ color: palette.star }}>★ </Text> : null}{part.text}</Text>;
    })}
  </Text>;
  if (!line.expandable) return text;
  return <Pressable accessibilityRole="button" accessibilityState={{ expanded }}
    onPress={() => setExpanded(value => !value)}>{text}</Pressable>;
}

function Title({ model, palette, onOpen, onOpenLink, onLongPress }) {
  if (model.titleLinks?.length) {
    return <View style={styles.titleColumn}>
      {model.titleLinks.map((link, index) => <Pressable key={`${link.url}-${index}`}
        accessibilityRole="link" accessibilityLabel={link.label}
        onPress={onOpenLink ? () => onOpenLink(link.url) : undefined} onLongPress={onLongPress}
        disabled={!onOpenLink} style={styles.titleLinkPress}>
        <Text numberOfLines={1} style={[index === 0 ? styles.title : styles.titleSecondary, {
          color: index === 0 ? palette.text : palette.textMuted,
        }]}>{link.label}</Text>
      </Pressable>)}
    </View>;
  }
  const text = <Text numberOfLines={model.wrapTitle ? undefined : 1} style={[styles.title, { color: palette.text }]}>{model.title}</Text>;
  if (!onOpen) return <View style={styles.titleColumn}>{text}</View>;
  return <Pressable accessibilityRole="link" accessibilityLabel={model.accessibilityLabel || model.title} onPress={onOpen} onLongPress={onLongPress}
    style={styles.titleColumn}>{text}</Pressable>;
}

// The rating picker dialog. Shared with the card's press-and-hold menu ("Edit Rating").
export function RatingDialog({ visible, onClose, title, closeLabel, palette, value, scaleMax = 10, renderRating, onSelect }) {
  return <Modal visible={visible} transparent animationType="fade" statusBarTranslucent onRequestClose={onClose}>
    <Pressable accessibilityRole="button" accessibilityLabel={closeLabel} onPress={onClose} style={styles.modalBackdrop}>
      <View accessibilityViewIsModal onStartShouldSetResponder={() => true}
        style={[styles.ratingDialog, { backgroundColor: palette.card, borderColor: palette.border }]}>
        <Text style={[styles.ratingTitle, { color: palette.text }]}>{title}</Text>
        {renderRating({ value, label: title, scaleMax, palette: palette.rating, onSelect })}
      </View>
    </Pressable>
  </Modal>;
}

function Rating({ model, palette, dialogPalette = palette, labels, renderRating, onRate, readOnly }) {
  const rating = model.rating;
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(rating?.value ?? null);

  useEffect(() => {
    setValue(rating?.value ?? null);
  }, [rating?.value]);

  if (!rating) return null;
  if (readOnly || !model.ratingEditable || !renderRating) {
    if (rating.label == null) return null;
    return <View accessible accessibilityLabel={`${labels.rate}: ${rating.label}`} style={styles.ratingReadOnly}>
      <Star color={palette.star} />
      <Text style={[styles.ratingValue, { color: palette.star }]}>{rating.label}</Text>
    </View>;
  }
  // An unrated card shows no star: it was a small touch target that sat there all the time.
  // Rating an unrated item is "Edit Rating" in the press-and-hold menu.
  if (value == null) return null;
  function select(score) {
    setValue(score);
    setOpen(false);
    onRate?.(score);
  }
  return <View style={styles.ratingWrap}>
    <Pressable accessibilityRole="button" accessibilityLabel={rating.rateLabel || labels.rate}
      accessibilityState={{ expanded: open }} onPress={() => setOpen(true)} style={styles.ratingButton}>
      <Star color={palette.star} />
      <Text style={[styles.ratingValue, { color: palette.star }]}>{value}</Text>
    </Pressable>
    <RatingDialog visible={open} onClose={() => setOpen(false)} title={rating.rateLabel || labels.rate}
      closeLabel={labels.close} palette={dialogPalette} value={value} scaleMax={rating.scaleMax || 10}
      renderRating={renderRating} onSelect={select} />
  </View>;
}

function AltTitle({ label, open, onPress, palette }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label}
    accessibilityState={{ expanded: open }} onPress={onPress} style={styles.altButton}>
    <Text style={[styles.altIcon, { color: palette.textMuted }]}>ⓘ</Text>
  </Pressable>;
}

function CardMetadata({ model, palette, labels, onOpen, onOpenLink, onLongPress, onRate, renderRating, readOnly, selecting, altOpen, setAltOpen, revealed = true, dialogPalette }) {
  const lines = model.lines?.map((line, index) => shouldShowMediaCardLine(model, line, revealed)
    ? <Line key={index} line={line} palette={palette} /> : null);
  // Artwork-only cards (a calendar cell) carry the title as an accessible label instead.
  if (model.density === 'compact') return null;
  return <>
    {model.subtitleAbove ? lines : null}
    <View style={styles.titleRow}>
      <Title model={model} palette={palette} onOpen={selecting ? undefined : onOpen}
        onOpenLink={selecting ? undefined : onOpenLink} onLongPress={selecting ? undefined : onLongPress} />
      {!selecting && model.altTitle ? <AltTitle label={labels.altTitle} open={altOpen}
        onPress={() => setAltOpen(current => !current)} palette={palette} /> : null}
      {model.scoreText != null ? <View style={styles.score}>
        <Star color={palette.star} />
        <Text style={[styles.ratingValue, { color: palette.star }]}>{model.scoreText}</Text>
      </View> : null}
      <Rating model={model} palette={palette} dialogPalette={dialogPalette} labels={labels}
        renderRating={renderRating} onRate={onRate} readOnly={readOnly || selecting} />
    </View>
    {!selecting && altOpen && model.altTitle ? <Text style={[styles.altText, { color: palette.textMuted }]}>{model.altTitle}</Text> : null}
    {model.subtitleAbove ? null : lines}
  </>;
}

// Memoized on its props: a list re-render (a shelf arriving, a page appended)
// skips cards whose model and callbacks are unchanged. Parents pass stable
// props for this to hold; a changed model still re-renders the card.
const MediaCardBody = React.memo(function MediaCardBody({
  model,
  labels = {},
  palette,
  width = 168,
  selection,
  actions,
  onOpen,
  onOpenLink,
  onAction,
  onLongPress,
  onReorder,
  onReorderDrag,
  dragging = false,
  readOnly = false,
  embedded = false,
  onRevealChange,
  revealed,
  renderActionIcon,
  onRate,
  renderRating,
  style,
}) {
  const colors = resolvePalette(palette);
  const copy = {
    altTitle: 'Show alternative title',
    nextEpisode: 'Jump to next episode',
    nextEpisodeCompact: 'Next',
    noStatus: 'No Status',
    rate: 'Rate',
    close: 'Close',
    dragHint: 'Drag to reorder or use the step buttons',
    ...labels,
  };
  const [altOpen, setAltOpen] = useState(false);
  const cardRef = useRef(null);
  const [localRevealed, setLocalRevealed] = useState(false);
  const activeSelection = readOnly ? undefined : selection;
  const shownActions = readOnly ? null : (actions === undefined ? model.actions : actions);
  const isRevealed = revealed === undefined ? localRevealed : revealed;

  function longPress() {
    if (!onLongPress || activeSelection?.active || readOnly) return;
    if (cardRef.current?.measureInWindow) {
      cardRef.current.measureInWindow((x, y, width, height) => onLongPress({ x, y, width, height }));
    } else onLongPress(null);
  }

  function setReveal(value) {
    if (revealed === undefined) setLocalRevealed(value);
    onRevealChange?.(value);
  }

  function open() {
    if (activeSelection?.active) {
      activeSelection.toggle?.();
      return;
    }
    if (shouldRevealMediaCardActions(shownActions, isRevealed)) {
      setReveal(true);
      return;
    }
    onOpen?.();
  }

  const rowOpen = activeSelection?.active ? activeSelection.toggle : onOpen;

  function gatedOpen() {
    if (!activeSelection?.active && shouldRevealMediaCardActions(shownActions, isRevealed)) {
      setReveal(true);
      return;
    }
    onOpen?.();
  }

  function gatedOpenLink(href) {
    if (!activeSelection?.active && shouldRevealMediaCardActions(shownActions, isRevealed)) {
      setReveal(true);
      return;
    }
    onOpenLink?.(href);
  }

  // A read-only card with nowhere to go is a picture, not a button, so it can sit inside one.
  const still = readOnly && !onOpen;

  if (model.layout === 'row') {
    // `rowSplit` (the search list) puts the title block and the actions on one
    // line, actions at the end, like the web's list rows.
    const split = Boolean(model.rowSplit);
    const metadata = <>
      <CardMetadata model={model} palette={colors} labels={copy} onOpen={onOpen}
        onOpenLink={onOpenLink} onLongPress={onLongPress ? longPress : undefined} onRate={onRate} renderRating={renderRating} readOnly={readOnly}
        selecting={activeSelection?.active} altOpen={altOpen} setAltOpen={setAltOpen} />
      {model.matched ? <Text numberOfLines={1} accessibilityLabel={model.matched.title}
        style={[styles.matched, { color: colors.textMuted }]}>{model.matched.text}</Text> : null}
    </>;
    const actionRow = shownActions && !activeSelection?.active ? <MediaCardActionRow actions={shownActions}
      palette={colors} onAction={onAction} renderIcon={renderActionIcon} /> : null;
    // `rowSize: 'compact'` is the ranked-list row (Statistics): a small thumbnail, with an optional
    // `rank` before it and `artworkShape: 'round'` for people and studios.
    const compact = model.rowSize === 'compact';
    return <View ref={cardRef} style={[styles.row, compact && styles.rowCompact, split && styles.rowSplit, split && model.rowWidth ? { width: model.rowWidth } : null, style]}>
      {model.rank != null ? <Text style={[styles.rank, { color: colors.textMuted }]}>{model.rank}</Text> : null}
      <View style={[split ? styles.rowArtworkSplit : styles.rowArtwork, compact && styles.rowArtworkCompact,
        model.artworkShape === 'round' && styles.rowArtworkRound]}>
        <Artwork model={model} palette={colors} selection={activeSelection} onPress={rowOpen}
          onLongPress={onLongPress ? longPress : undefined} />
      </View>
      {split
        ? <View style={styles.rowBodySplit}>
          <View style={styles.rowMeta}>{metadata}</View>
          {actionRow}
        </View>
        : <View style={styles.rowBody}>{metadata}{actionRow}</View>}
    </View>;
  }

  // A grid card's text sits on the dark scrim in every theme, as on the web, so
  // it stays light whatever the theme. Dialogs still follow the theme.
  const onScrim = { ...colors, ...onArtwork };

  function cornerChips(top) {
    return model.cornerChips?.filter(chip => (!activeSelection?.active || (!chip.href && !chip.action))
      && shouldShowMediaCardCorner(model, chip, isRevealed)
      && [styles.topLeft, styles.topRight].includes(cornerPosition(chip)) === top)
      .map((chip, index) => <CornerChip key={`${chip.kind}-${index}`}
        chip={chip} palette={colors} labels={copy} onOpenLink={gatedOpenLink} onAction={onAction}
        compact={typeof width === 'number' && width <= 120} />);
  }

  return <View ref={cardRef} style={[styles.card, {
    width,
    backgroundColor: embedded ? 'transparent' : colors.card,
    // Border width is constant: widening it for the highlight would shrink
    // the content box (and the poster with it) by a frame on every move of
    // the highlight, which the web card avoids with an overlay ring.
    borderColor: embedded ? 'transparent' : colors.border,
    borderWidth: 1,
  }, style]}
    onPointerEnter={event => {
      if (event?.nativeEvent?.pointerType === 'mouse' && (shownActions || model.hoverMetadata) && !activeSelection?.active) setReveal(true);
    }}
    onPointerLeave={event => {
      if (event?.nativeEvent?.pointerType === 'mouse' && (shownActions || model.hoverMetadata) && !activeSelection?.active) setReveal(false);
    }}>
    <View style={styles.artworkWrap}>
      <View style={styles.artworkStage}>
        <Artwork model={model} palette={colors} selection={activeSelection} onPress={still ? undefined : open}
          onLongPress={onLongPress ? longPress : undefined} />
        {cornerChips(false)}
        <ProgressBar bar={model.progressBar} palette={colors} />
      </View>
      {/* Top chips sit above the scrim, as on the web: on a short card it reaches the top.
          Bottom chips stay under the title block. */}
      <View pointerEvents="box-none" style={styles.chipLayer}>
        {model.statusChip?.kind === 'media-type'
          ? <MediaTypeChip chip={model.statusChip} palette={colors} selecting={activeSelection?.active} />
          : <StatusChip chip={model.statusChip} palette={colors} labels={copy} selecting={activeSelection?.active} />}
        {cornerChips(true)}
      </View>
      {model.density === 'compact' ? null : <View style={styles.bodyStack}>
        <CardScrim style={styles.scrim} />
        <View pointerEvents={activeSelection?.active ? 'none' : undefined} style={styles.body}>
          <CardMetadata model={model} palette={onScrim} dialogPalette={colors} labels={copy} onOpen={still ? undefined : gatedOpen}
            onOpenLink={gatedOpenLink} onLongPress={onLongPress ? longPress : undefined} onRate={onRate} renderRating={renderRating} readOnly={readOnly}
            selecting={activeSelection?.active} altOpen={altOpen} setAltOpen={setAltOpen} revealed={isRevealed} />
        </View>
      </View>}
      {shownActions && !activeSelection?.active ? <MediaCardActions actions={shownActions}
        palette={colors} labels={copy} revealed={isRevealed} onOpen={onOpen}
        onAction={onAction} onReorder={onReorder} onReorderDrag={onReorderDrag}
        dragging={dragging} renderIcon={renderActionIcon}
        onLongPress={onLongPress ? longPress : undefined}
        style={typeof width === 'number'
          ? { top: 0, height: width / (Number(model.aspectRatio) || ASPECT[model.shape] || ASPECT.poster) }
          : { top: 0, aspectRatio: Number(model.aspectRatio) || ASPECT[model.shape] || ASPECT.poster }} /> : null}
    </View>
    {/* Highlight ring, drawn over the card like the web card's: an outline
        on the card itself would resize the artwork when it moves. */}
    {model.highlighted ? <View pointerEvents="none" accessible={false}
      style={[styles.highlightRing, { borderColor: colors.accent || colors.link }]} /> : null}
  </View>;
});

// The card every surface uses. It adds the press-and-hold menu (Edit Lists, Edit Rating, Edit
// Status, Edit Tracking, View History) from the actions and callbacks it is given, so a surface
// that passes `onAction`, `onRate` and `renderRating` (and `onStatus` for tracked items) gets the
// whole menu without building one. A surface that passes its own `onLongPress` keeps it.
export const MediaCard = React.memo(function MediaCard(props) {
  const { model, actions, readOnly, selection, dragging, onAction, onRate, onStatus, renderRating,
    palette, labels, onLongPress } = props;
  const [ratingOpen, setRatingOpen] = useState(false);
  const shownActions = readOnly ? null : (actions === undefined ? model.actions : actions);
  const canRate = Boolean(!readOnly && model.ratingEditable && renderRating && onRate);
  const menu = readOnly || selection?.active || dragging || onLongPress
    ? []
    : buildCardMenu(model, { actions: shownActions, canRate, canStatus: Boolean(onStatus) });
  const body = <MediaCardBody {...props} />;
  const NativeCardMenu = getCardMenu();
  if (!menu.length || !NativeCardMenu) return body;
  const colors = resolvePalette(palette);
  const copy = { rate: 'Rate', close: 'Close', ...labels };

  function onPressMenu(event) {
    const id = event.nativeEvent.event;
    if (id === 'rating') setRatingOpen(true);
    else if (id.startsWith('status-')) onStatus?.(id.slice(7));
    else if (id.startsWith('action-')) onAction?.(shownActions.items[Number(id.slice(7))]);
  }

  return <>
    <NativeCardMenu actions={menu} palette={{ ...colors, overlay: 'rgba(0, 0, 0, 0.55)' }}
      onPressAction={onPressMenu}>{body}</NativeCardMenu>
    {ratingOpen ? <RatingDialog visible onClose={() => setRatingOpen(false)}
      title={model.rating?.rateLabel || copy.rate} closeLabel={copy.close} palette={colors}
      value={model.rating?.value ?? null} scaleMax={model.rating?.scaleMax || 10} renderRating={renderRating}
      onSelect={score => { setRatingOpen(false); onRate(score); }} /> : null}
  </>;
});

const styles = StyleSheet.create({
  card: { position: 'relative', borderWidth: 1, borderRadius: 8, overflow: 'hidden' },
  highlightRing: {
    position: 'absolute', top: 0, left: 0, right: 0, bottom: 0,
    borderWidth: 2, borderRadius: 8, zIndex: 30,
  },
  artworkWrap: { position: 'relative' },
  artworkStage: { position: 'relative' },
  chipLayer: { position: 'absolute', left: 0, right: 0, top: 0, bottom: 0, zIndex: 12 },
  artworkFrame: {
    width: '100%',
    overflow: 'hidden',
    alignItems: 'center',
    justifyContent: 'center',
  },
  artworkPlaceholder: { paddingHorizontal: 8, textAlign: 'center', fontSize: 11, fontWeight: '600' },
  body: { padding: 10, gap: 2, zIndex: 1 },
  bodyStack: { position: 'absolute', left: 0, right: 0, bottom: 0, zIndex: 11 },
  // The web card darkens a fixed 3rem above its body, not a percentage of the
  // body, so square and 2:3 cards read the same.
  scrim: { position: 'absolute', left: 0, right: 0, bottom: 0, top: -48, zIndex: 0 },
  titleRow: { flexDirection: 'row', alignItems: 'center', gap: 4, minWidth: 0 },
  titleColumn: { flex: 1, minWidth: 0 },
  titleLinkPress: { minWidth: 0 },
  title: { fontSize: 14, fontWeight: '600', lineHeight: 18 },
  titleSecondary: { fontSize: 11, fontWeight: '500', lineHeight: 15 },
  altButton: { width: 20, height: 20, alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  altIcon: { fontSize: 13 },
  altText: { fontSize: 11, lineHeight: 15, marginTop: 2 },
  line: { fontSize: 11, lineHeight: 15, marginTop: 2 },
  keepLine: { flexDirection: 'row' },
  provenance: { fontSize: 10, lineHeight: 14, marginTop: 1 },
  matched: { fontSize: 11, lineHeight: 15, marginTop: 2 },
  score: { flexDirection: 'row', alignItems: 'center', gap: 2, flexShrink: 0 },
  chip: { position: 'absolute', flexDirection: 'row', alignItems: 'center', gap: 6,
    borderRadius: 6, paddingHorizontal: 8, paddingVertical: 4, maxWidth: '90%' },
  statusChip: { top: 8, left: 8, zIndex: 6, height: 24, justifyContent: 'center', paddingVertical: 0 },
  statusChipSelecting: { top: 38 },
  chipText: { fontSize: 11, fontWeight: '600' },
  chipGlyph: { fontSize: 16, fontWeight: '700', lineHeight: 16 },
  mediaChipText: { fontSize: 9, fontWeight: '700', letterSpacing: 0.4, textTransform: 'uppercase' },
  cornerChip: { position: 'absolute', height: 24, justifyContent: 'center', borderRadius: 6,
    paddingHorizontal: 8, paddingVertical: 0, zIndex: 10, maxWidth: '90%' },
  cornerText: { fontSize: 11, fontWeight: '600', lineHeight: 16 },
  artworkOverlay: { borderRadius: 999 },
  cornerChipRow: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  topLeft: { top: 8, left: 8 },
  topRight: { top: 8, right: 8 },
  bottomRight: { bottom: 9, right: 6 },
  bottomLeft: { bottom: 9, left: 6 },
  progressTrack: { position: 'absolute', left: 0, right: 0, bottom: 0, height: 3, zIndex: 20 },
  progressFill: { height: '100%' },
  selection: { position: 'absolute', top: 6, left: 6, zIndex: 20, width: 24, height: 24,
    borderRadius: 4, borderWidth: 2, alignItems: 'center', justifyContent: 'center' },
  selectionCheck: { fontSize: 14, fontWeight: '700' },
  ratingWrap: { flexShrink: 0 },
  ratingButton: { flexDirection: 'row', alignItems: 'center', gap: 2, minHeight: 20, paddingHorizontal: 2 },
  ratingReadOnly: { flexDirection: 'row', alignItems: 'center', gap: 2, flexShrink: 0 },
  ratingValue: { fontSize: 11, fontWeight: '600' },
  modalBackdrop: { flex: 1, backgroundColor: 'rgba(0, 0, 0, 0.6)',
    alignItems: 'center', justifyContent: 'center', padding: 24 },
  ratingDialog: { width: '100%', maxWidth: 320, borderRadius: 12, borderWidth: 1, padding: 16, gap: 8 },
  ratingTitle: { fontSize: 14, fontWeight: '600' },
  row: { flexDirection: 'row', gap: 12, padding: 12, alignItems: 'flex-start' },
  rowArtwork: { width: 64 },
  rowCompact: { padding: 0, paddingVertical: 4, gap: 10, alignItems: 'center' },
  rowArtworkCompact: { width: 40, borderRadius: 6, overflow: 'hidden' },
  rowArtworkRound: { borderRadius: 20 },
  rank: { width: 16, fontSize: 14, fontWeight: '500' },
  rowSplit: { alignItems: 'center', padding: 16 },
  rowArtworkSplit: { width: 64 },
  rowBodySplit: { flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  rowMeta: { flex: 1, minWidth: 0 },
  rowBody: { flex: 1, minWidth: 0 },
});
