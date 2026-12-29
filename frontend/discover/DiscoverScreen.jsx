import { uiLabels } from '../ui/uiText';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { Chip } from '../settings/Chip';
import { PageHeading, PageSection, PageState } from '../pages/PageChrome';
import { actionIcons } from '../ui/actionIcons';
import { Button } from '../ui/Button';
import { IconButton } from '../ui/IconButton';
import { ShelfSkeleton } from '../ui/HomeShelves';
import { MediaCard } from '../ui/MediaCard';
import { libraryGridLayout } from '../ui/mediaCardSizing';
import { Rail } from '../ui/Rail';
import { Toast } from '../ui/MediaCardFormControls';
import { sectionSpacing } from '../ui/sectionSpacing';
import { textRoles } from '../ui/textRoles';
import { themePalette } from '../ui/themePalette';

// Discover is a stack of shelves (A-BROWSE): the page heading with its two
// actions, the media-type chips, then one Rail per recommendation row. Every
// piece is the app's shared one; this file only decides order and copy.

const defaultPalette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'border', 'accent', 'accentText',
  'warning', 'success', 'danger',
], {
  radius: 8,
});

export const defaultLabels = uiLabels({
  mediaType: 'Media type',
  showMore: 'Show More Rows',
  showFewer: 'Show Fewer Rows',
  refresh: 'Refresh recommendations',
  refreshBackground: 'Refreshing recommendations in background...',
  refreshDone: 'Recommendations refreshed.',
  undo: 'Undo',
  dismiss: 'Dismiss',
  scrollLeft: 'Scroll left',
  scrollRight: 'Scroll right',
  hiddenTitle: 'Hidden From Discover',
  hiddenBody: 'Most recently changed first, so forgotten hides are easy to find again.',
  hiddenItem: 'item',
  hiddenItems: 'items',
  hiddenEmptyTitle: 'Nothing hidden right now',
  hiddenEmptyBody: 'Items you hide from Discover will show up here.',
  emptyTitle: 'No Discover rows available',
  emptyBody: 'Try another media type or start tracking more items.',
  loadingTitle: 'Building Discover rows',
  loadingBody: 'Recommendations are refreshing in the background and will appear automatically.',
  rowEmptyContinue: 'Nothing to continue yet. Track something as in progress and it will appear here.',
  rowEmptyDefault: 'No items matched this row right now.',
  previewEmpty: 'No items matched this row right now.',
  rate: 'Rate',
  close: 'Close',
  open: 'Open',
  altTitle: 'Show alternative title',
  nextEpisode: 'Jump to next episode',
  noStatus: 'No Status',
  retry: 'Try again',
  error: 'Discover could not be loaded',
  actionFailed: 'That did not work. Try again.',
});

function resolvePalette(palette) {
  return { ...defaultPalette, ...(palette || {}) };
}

function copyFor(labels) {
  return { ...defaultLabels, ...(labels || {}) };
}

function countLabel(copy, count) {
  return `${count} ${count === 1 ? copy.hiddenItem : copy.hiddenItems}`;
}

/**
 * One scrolling row of exclusive category chips (C-SELECT.3). The selected chip
 * is tinted, carries a check and is scrolled into view. The caller owns the
 * value; `onEdgeChange({ start, end })` says which sides hold more chips so a
 * browser adapter can fade them.
 */
export function DiscoverTabs({ items = [], selected, onSelect, label, palette = {}, outlined = false, onEdgeChange }) {
  const scroller = useRef(null);
  const chips = useRef({});
  const view = useRef({ x: 0, width: 0, content: 0 });

  const reportEdges = useCallback(() => {
    const { x, width, content } = view.current;
    if (width > 0 && content > 0) onEdgeChange?.({ start: x > 2, end: x + width < content - 2 });
  }, [onEdgeChange]);

  const reveal = useCallback(animated => {
    const chip = chips.current[selected];
    const { x, width, content } = view.current;
    if (!chip || !width || !content) return;
    if (chip.x >= x && chip.x + chip.width <= x + width) return;
    const target = Math.max(0, Math.min(content - width, chip.x - (width - chip.width) / 2));
    scroller.current?.scrollTo?.({ x: target, y: 0, animated });
  }, [selected]);

  useEffect(() => { reveal(true); }, [reveal]);

  const measured = change => {
    Object.assign(view.current, change);
    reveal(false);
    reportEdges();
  };

  return <ScrollView ref={scroller} horizontal showsHorizontalScrollIndicator={false}
    role="group" accessibilityLabel={label} scrollEventThrottle={32}
    onLayout={event => measured({ width: event.nativeEvent.layout.width })}
    onContentSizeChange={content => measured({ content })}
    onScroll={event => { view.current.x = event.nativeEvent.contentOffset.x; reportEdges(); }}
    contentContainerStyle={styles.chipRow}>
    {items.map(item => {
      const active = selected === item.value;
      return <Chip key={item.value} filter outlined={outlined} label={item.label} pressed={active} palette={palette}
        onPress={() => onSelect?.(item.value)}
        onLayout={event => {
          const { x, width } = event.nativeEvent.layout;
          chips.current[item.value] = { x, width };
          if (active) reveal(false);
        }} />;
    })}
  </ScrollView>;
}

/** The page title, its supporting line and the page's two actions. Refreshing
 * shows in the refresh button; the shelves below stay as they are. */
export function DiscoverHeader({
  title,
  subtitle,
  hideActions = false,
  showMore = false,
  onToggleShowMore,
  onRefresh,
  refreshing = false,
  labels,
  palette: paletteOverrides,
}) {
  const palette = resolvePalette(paletteOverrides);
  const copy = copyFor(labels);
  return <View>
    <PageHeading title={title} subtitle={subtitle} palette={palette}
      actions={hideActions ? null : <>
        <Button label={showMore ? copy.showFewer : copy.showMore} tone="surface" size="sm"
          width="auto" onPress={onToggleShowMore} />
        <IconButton icon={actionIcons.refresh} label={copy.refresh} busy={refreshing} disabled={refreshing}
          palette={{ ...palette, surface: palette.surfaceStrong, surfaceHover: palette.surfaceMuted || palette.surface }}
          onPress={onRefresh} />
      </>} />
    <Text style={styles.srOnly} accessibilityLiveRegion="polite">{refreshing ? copy.refreshBackground : ''}</Text>
  </View>;
}

/** The result of an action whose effect is off screen: a hide or plan with its
 * undo, or a finished refresh. One at a time; the adapter floats it. */
export function DiscoverToast({
  toast,
  refreshStatus,
  labels,
  palette: paletteOverrides,
  onDismissRefreshStatus,
  onDismissToast,
  onUndo,
}) {
  const palette = resolvePalette(paletteOverrides);
  const copy = copyFor(labels);
  const action = Boolean(toast?.visible && (toast.message || toast.undoToken));
  if (!action && !refreshStatus?.visible) return null;
  return <Toast palette={palette} dismissLabel={copy.dismiss}
    message={action ? toast.message : refreshStatus.message || copy.refreshDone}
    onDismiss={action ? onDismissToast : onDismissRefreshStatus}>
    {action && toast.undoToken ? <Button label={copy.undo} size="sm" width="auto" onPress={onUndo} /> : null}
  </Toast>;
}

export function DiscoverState({
  kind = 'empty',
  labels,
  itemWidth,
  palette: paletteOverrides,
}) {
  const palette = resolvePalette(paletteOverrides);
  const copy = copyFor(labels);
  const { width } = useWindowDimensions();
  // Shelves at their final size, so nothing moves when the rows arrive.
  if (kind === 'loading') {
    return <PageSection title={copy.loadingTitle} copy={copy.loadingBody} palette={palette}>
      <View style={{ gap: sectionSpacing(width) }}>
        <ShelfSkeleton labels={{ loadingRow: copy.loadingTitle }} palette={palette} itemWidth={itemWidth} />
        <ShelfSkeleton labels={{ loadingRow: copy.loadingTitle }} palette={palette} itemWidth={itemWidth} />
      </View>
    </PageSection>;
  }
  const hidden = kind === 'hidden-empty';
  return <PageState state="empty" palette={palette} empty={{
    title: hidden ? copy.hiddenEmptyTitle : copy.emptyTitle,
    body: hidden ? copy.hiddenEmptyBody : copy.emptyBody,
  }} />;
}

function DiscoverCard({
  model,
  labels,
  palette,
  width,
  square = false,
  onOpenCard,
  onOpenLink,
  onAction,
  onRate,
  renderRating,
  renderActionIcon,
  readOnly,
}) {
  return <MediaCard model={model} width={width} labels={labels} palette={palette}
    variant={square ? 'grid-square' : 'grid'}
    readOnly={readOnly}
    onOpen={() => onOpenCard?.(model.href, model)}
    onOpenLink={href => onOpenLink?.(href)}
    onAction={action => onAction?.(model, action)}
    onRate={onRate ? score => onRate(model, score) : undefined}
    renderRating={renderRating}
    renderActionIcon={renderActionIcon} />;
}

const gridGap = 16;
const mobileGridGap = 12;
const gridMinCardWidth = 180;

export function mediaGridMetrics(width, mobileGridLayout, viewportWidth = width + 32) {
  if (!width) return { columns: 3, gap: gridGap, cardWidth: undefined };
  if (width <= 600) {
    const { width: cardWidth, gap } = libraryGridLayout(Math.min(viewportWidth, 768), mobileGridLayout, width);
    return { columns: Math.floor((width + gap + 0.01) / (cardWidth + gap)), gap, cardWidth };
  }
  const gap = width <= 768 ? mobileGridGap : gridGap;
  const columns = Math.max(1, Math.floor((width + gap) / (gridMinCardWidth + gap)));
  return { columns, gap, cardWidth: (width - gap * (columns - 1)) / columns };
}

/** One recommendation row: the same shelf Home and Search draw. A row holds
 * its whole short list, so there is no page behind its title. */
export function DiscoverRow({
  row,
  labels,
  palette: paletteOverrides,
  itemWidth,
  initialScrollIndex,
  // The native app passes its windowed rail.
  railComponent: RailComponent = Rail,
  ...cardProps
}) {
  if (!row) return null;
  const palette = resolvePalette(paletteOverrides);
  const copy = copyFor(labels);
  const items = row.items || [];
  const square = items[0]?.mediaType === 'podcast' || items[0]?.mediaType === 'music';
  return <RailComponent title={row.title} summary={row.why} titleInfo={row.matchSignal || undefined}
      items={items} itemWidth={itemWidth} initialScrollIndex={initialScrollIndex}
      emptyLabel={row.emptyLabel || (row.continueRow ? copy.rowEmptyContinue : copy.rowEmptyDefault)}
      scrollLeftLabel={copy.scrollLeft} scrollRightLabel={copy.scrollRight}
      accessibilityLabel={row.title} palette={palette}
      renderItem={item => <DiscoverCard {...cardProps} model={square ? { ...item, shape: 'square' } : item}
        width={itemWidth} square={square} labels={copy} palette={palette} />} />;
}

export function DiscoverRows({
  rows = [],
  loading = false,
  labels,
  palette,
  itemWidth,
  ...rowProps
}) {
  const { width } = useWindowDimensions();
  if (!rows.length) return <DiscoverState kind={loading ? 'loading' : 'empty'} labels={labels} palette={palette} itemWidth={itemWidth} />;
  return <View style={{ gap: sectionSpacing(width) }}>
    {rows.map(row => <DiscoverRow key={row.key} {...rowProps} row={row} labels={labels} palette={palette} itemWidth={itemWidth} />)}
  </View>;
}

export function DiscoverHidden({
  entries = [],
  count,
  countLabel: countLabelOverride,
  labels,
  palette: paletteOverrides,
  onOpenCard,
  onOpenLink,
  onAction,
  onRate,
  renderRating,
  renderActionIcon,
  mobileGridLayout,
  initialGridWidth = 0,
}) {
  const { width: viewportWidth } = useWindowDimensions();
  const [gridWidth, setGridWidth] = useState(initialGridWidth || 0);
  const onGridLayout = useCallback(event => {
    const width = event?.nativeEvent?.layout?.width || 0;
    setGridWidth(current => (Math.abs(current - width) < 0.5 ? current : width));
  }, []);
  const palette = resolvePalette(paletteOverrides);
  const copy = copyFor(labels);
  const total = count == null ? entries.length : count;
  const totalLabel = countLabelOverride || countLabel(copy, total);
  const { cardWidth, gap } = mediaGridMetrics(gridWidth, mobileGridLayout, viewportWidth);
  return <PageSection title={copy.hiddenTitle} copy={copy.hiddenBody} palette={palette}
    actions={entries.length ? <Text style={[textRoles.meta, { color: palette.textMuted }]}>{totalLabel}</Text> : null}>
    {entries.length ? <View style={[styles.hiddenGrid, { gap }]} onLayout={onGridLayout}>
      {entries.map((entry, index) => <View key={entry.cardKey || entry.key || index}
        style={[styles.hiddenCard, cardWidth ? { width: cardWidth } : null]}>
        <DiscoverCard model={entry} width={cardWidth}
          square={entry.mediaType === 'music' || entry.mediaType === 'podcast'}
          labels={copy} palette={palette}
          onOpenCard={onOpenCard} onOpenLink={onOpenLink} onAction={onAction} onRate={onRate}
          renderRating={renderRating} renderActionIcon={renderActionIcon} />
      </View>)}
    </View> : <DiscoverState kind="hidden-empty" labels={labels} palette={palette} />}
  </PageSection>;
}

export function DiscoverPreview({ row, labels, ...rowProps }) {
  const copy = copyFor(labels);
  return <DiscoverRow {...rowProps} labels={labels}
    row={{ ...row, key: row?.key || 'preview', items: row?.items || [], emptyLabel: copy.previewEmpty }} />;
}

export function DiscoverScreen({
  mobileGridLayout,
  mediaOptions = [],
  selectedMediaType = 'all',
  // The tab whose content is on screen; the last one stays until the next loads.
  shownMediaType = selectedMediaType,
  onSelectMedia,
  // The browser frames the chips to fade the side that holds more. It receives
  // a function of `onEdgeChange`.
  chipFrame: ChipFrame = null,
  rows = [],
  hidden = { entries: [], count: 0 },
  loading = false,
  search = null,
  labels,
  palette: paletteOverrides,
  itemWidth,
  railComponent,
  // A preset shelf above the recommendation rows (the anime season row).
  lead = null,
  // Android draws resting filter chips as outlines; iOS and web fill them.
  outlineChips = false,
  // A state that replaces the rows, such as a failed load with its retry.
  state = null,
  ...cardProps
}) {
  const palette = resolvePalette(paletteOverrides);
  const copy = copyFor(labels);
  const { width } = useWindowDimensions();
  const isHidden = shownMediaType === 'hidden';
  const chips = onEdgeChange => <DiscoverTabs items={mediaOptions} selected={selectedMediaType} onSelect={onSelectMedia}
    label={copy.mediaType} outlined={outlineChips} palette={palette} onEdgeChange={onEdgeChange} />;
  return <View style={styles.screen}>
    {search}
    {ChipFrame ? <ChipFrame>{chips}</ChipFrame> : chips()}
    {state || (isHidden
      ? <DiscoverHidden {...cardProps} mobileGridLayout={mobileGridLayout} entries={hidden.entries || []}
        count={hidden.count} countLabel={hidden.countLabel} labels={labels} palette={palette} />
      : <View style={{ gap: sectionSpacing(width) }}>
        {lead}
        <DiscoverRows {...cardProps} rows={rows} loading={loading} labels={labels} palette={palette}
          itemWidth={itemWidth} railComponent={railComponent} />
      </View>)}
  </View>;
}

const styles = StyleSheet.create({
  screen: { gap: 24 },
  hiddenGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: gridGap },
  hiddenCard: { minWidth: 0 },
  chipRow: { gap: 8 },
  srOnly: { position: 'absolute', width: 0, height: 0, overflow: 'hidden', opacity: 0 },
});
