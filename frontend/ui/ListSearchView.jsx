import React, { useRef, useState } from 'react';
import {
  Image,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import { Badge } from './Badge';
import { Button } from './Button';
import { MediaCard } from './MediaCard';
import { RatingSheet } from './RatingSheet';
import { FormError, FormSelect, FormStatus, FormTextField } from './MediaCardFormControls';

const DEFAULT_PALETTE = {
  background: '#18181b',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentText: '#ffffff',
  danger: '#ef4444',
  success: '#10b981',
  card: '#27272a',
  link: '#818cf8',
  star: '#facc15',
  placeholder: '#3f3f46',
  focusStyle: {},
};

const DEFAULT_LABELS = {
  addTitle: 'Add an Item',
  recommendTitle: 'Recommend an Item',
  addSubtitle: 'Search for media to add directly to this list.',
  recommendSubtitle: 'Search for media to recommend adding to this list.',
  search: 'Search',
  searchMovie: 'Search movies...',
  searchShow: 'Search shows...',
  searchBook: 'Search books...',
  searchGame: 'Search games...',
  searchAnime: 'Search anime...',
  mediaType: 'Media type',
  idle: 'Search for media above to get started',
  short: 'Keep typing. Enter at least 2 characters.',
  loading: 'Searching the providers…',
  error: 'The search could not load. Please try again in a moment.',
  noResults: 'No results found for',
  tryDifferent: 'Try a different search term',
  loadingMore: 'Loading more…',
  retry: 'Try again',
  add: 'Add to this list',
  recommend: 'Add Recommendation',
  alreadyInList: 'Already in this list',
  alreadyRecommended: 'Already recommended for this list',
  details: 'Details',
  synopsis: 'Synopsis',
  noSynopsis: 'No synopsis is available.',
  loadingDetails: 'Loading…',
  score: 'Score',
  year: 'Year',
  status: 'Status',
  format: 'Format',
  episodes: 'Episodes',
  seasons: 'Seasons',
  runtime: 'Runtime',
  pages: 'Pages',
  chapters: 'Chapters',
  volumes: 'Volumes',
  studios: 'Studio',
  permission: 'You do not have permission to use this flow for this list.',
  smart: 'Smart lists update from their rules and do not support manual additions.',
  back: 'Back',
  confirmAdd: 'Add',
  confirmRecommend: 'Recommend',
  adding: 'Adding…',
  cancel: 'Cancel',
  close: 'Close',
};

function mergePalette(palette) {
  return { ...DEFAULT_PALETTE, ...(palette || {}) };
}

function mergeLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function badgePalette(colors) {
  return {
    outline: { color: colors.textSecondary, borderColor: colors.border, borderWidth: 1 },
    indigo: { color: colors.accentText, backgroundColor: colors.accentStrong },
    success: { color: colors.success },
    danger: { color: colors.danger },
  };
}

export function ListItemSearch({
  mode = 'add',
  listName = '',
  query = '',
  mediaType,
  mediaTypes = [],
  results = [],
  status = 'idle',
  error,
  loadingMore = false,
  moreError = '',
  renderSheet,
  preview,
  labels: suppliedLabels,
  palette,
  onQueryChange,
  onMediaTypeChange,
  onLoadMore,
  onRetryMore,
  onSelectResult,
  onConfirmPreview,
  onClosePreview,
  onClose,
}) {
  const colors = mergePalette(palette);
  const copy = mergeLabels(suppliedLabels);
  const screen = useWindowDimensions();
  // The sheet is narrower than the window beside the Duo rail, so the cards fit the measured width.
  const [sheetWidth, setSheetWidth] = useState(0);
  const width = sheetWidth || screen.width - 32;
  const columns = width >= 920 ? 5 : width >= 720 ? 4 : width >= 520 ? 3 : 2;
  const cardWidth = Math.min(170, Math.max(120, Math.floor((width - 32 - (columns - 1) * 12) / columns)));
  const placeholders = {
    movie: copy.searchMovie,
    tv: copy.searchShow,
    book: copy.searchBook,
    game: copy.searchGame,
    anime: copy.searchAnime,
  };
  const placeholder = placeholders[mediaType] || copy.searchMovie;
  const isRecommend = mode === 'recommend';
  // The next page loads just before the end scrolls in, like the library. A first page shorter than the
  // screen never scrolls, so its size counts too.
  const scroll = useRef({ offset: 0, view: 0, content: 0 });
  const measure = next => {
    Object.assign(scroll.current, next);
    const { offset, view, content } = scroll.current;
    if (status === 'ready' && view && content && offset + view >= content - 200) onLoadMore?.();
  };

  // One sheet with two levels (C-SHEET-NAV): the results, and a title's details over them. The results stay
  // mounted underneath, so Back returns to the same place. The platform's sheet draws the title and buttons.
  const blocked = preview?.alreadyInList || preview?.alreadyRecommended;
  const level = preview ? {
    title: isRecommend ? copy.recommend : copy.add,
    back: { label: copy.back, onPress: onClosePreview },
    primaryAction: blocked ? undefined : { label: isRecommend ? copy.confirmRecommend : copy.confirmAdd,
      pendingLabel: copy.adding, busy: preview.busy, onPress: onConfirmPreview },
  } : {
    title: isRecommend ? copy.recommendTitle : copy.addTitle,
    subtitle: `${listName}\n${isRecommend ? copy.recommendSubtitle : copy.addSubtitle}`, subtitleColor: colors.textMuted,
  };
  return renderSheet({
    // Held for both levels: iOS breaks touch when a sheet's dismissal changes while it is open.
    open: true, editor: true, preventInteractiveDismiss: true, onClose, ...level,
    children: <>
        <ScrollView keyboardShouldPersistTaps="handled" style={styles.scroll} contentContainerStyle={styles.body}
          scrollEventThrottle={100} onLayout={({ nativeEvent: { layout } }) => { setSheetWidth(layout.width); measure({ view: layout.height }); }}
          onContentSizeChange={(_, content) => measure({ content })}
          onScroll={event => measure({ offset: event.nativeEvent.contentOffset.y })}>
          <View style={styles.controls}>
            <View style={styles.searchField}>
              <FormTextField label={copy.search} value={query} placeholder={placeholder}
                onChangeText={onQueryChange} palette={colors} />
            </View>
            <View style={styles.typeField}>
              <FormSelect label={copy.mediaType} value={mediaType} options={mediaTypes}
                onChange={onMediaTypeChange} palette={colors} />
            </View>
          </View>

          {status === 'loading' ? <FormStatus message={copy.loading} tone="loading" palette={colors} /> : null}
          {status === 'error' ? <FormError message={error || copy.error} palette={colors} /> : null}
          {status === 'permission' ? <FormError message={error || copy.permission} palette={colors} /> : null}
          {status === 'smart' ? <FormError message={error || copy.smart} palette={colors} /> : null}
          {status === 'short' ? <Text style={[styles.stateText, { color: colors.textMuted }]}>{copy.short}</Text> : null}

          {status === 'ready' && results.length ? <View style={styles.grid}>
            {results.map((result, index) => <View key={result.id || result.title || index} style={{ width: cardWidth }}>
              <MediaCard model={result.media} width={cardWidth} palette={colors}
                onOpen={() => onSelectResult?.(result)} />
            </View>)}
          </View> : null}

          {status === 'ready' && results.length === 0 ? <View style={styles.empty}>
            <Text style={[styles.emptyTitle, { color: colors.text }]}>{copy.noResults}</Text>
            <Text style={[styles.stateText, { color: colors.textMuted }]}>
              {query ? `"${query}"` : ''} · {copy.tryDifferent}
            </Text>
          </View> : null}

          {status === 'idle' ? <View style={styles.empty}>
            <Text style={[styles.stateText, { color: colors.textMuted }]}>{copy.idle}</Text>
          </View> : null}

          {status === 'ready' && loadingMore ? <FormStatus message={copy.loadingMore} tone="loading" palette={colors} /> : null}
          {status === 'ready' && moreError ? <View style={styles.more}>
            <FormError message={moreError} palette={colors} />
            <Button label={copy.retry} tone="surface" onPress={onRetryMore} palette={colors} />
          </View> : null}
        </ScrollView>
        {preview ? <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.body}
          style={[StyleSheet.absoluteFill, { backgroundColor: colors.sidebar || colors.background }]}>
          <ListItemDetails {...preview} palette={palette} labels={suppliedLabels} />
        </ScrollView> : null}
    </>,
  });
}

function DetailRow({ label, value, colors }) {
  if (value == null || value === '') return null;
  return <View style={styles.detailRow}>
    <Text style={[styles.detailLabel, { color: colors.textMuted }]}>{label}</Text>
    <Text style={[styles.detailValue, { color: colors.textSecondary }]}>{String(value)}</Text>
  </View>;
}

const DETAIL_KEYS = ['status', 'format', 'episodes', 'seasons', 'runtime', 'volumes', 'pages', 'chapters', 'studios'];

/** What a title is before it goes on the list: the body of the app's second level and of the browser's dialog. */
export function ListItemDetails({ media = {}, error, alreadyInList = false, alreadyRecommended = false,
  labels: suppliedLabels, palette }) {
  const colors = mergePalette(palette);
  const copy = mergeLabels(suppliedLabels);
  const badges = badgePalette(colors);
  const details = media.details || {};
  return <View style={styles.previewBody}>
    {error ? <FormError message={error} palette={colors} /> : null}
    <View style={styles.previewHeader}>
      <View style={[styles.posterFrame, { backgroundColor: colors.placeholder }]}>
        {media.image?.src ? <Image source={{ uri: media.image.src }} style={StyleSheet.absoluteFill}
          resizeMode="cover" accessible={false} /> : null}
      </View>
      <View style={styles.previewCopy}>
        <Text style={[styles.previewTitle, { color: colors.text }]}>{media.title}</Text>
        <Text style={[styles.stateText, { color: colors.textMuted }]}>{media.mediaTypeLabel}</Text>
        <Text style={[styles.stateText, { color: colors.textMuted }]}>{media.year || ''}</Text>
        {media.score != null ? <View style={styles.scoreRow}>
          <Text style={[styles.scoreStar, { color: colors.star }]}>★</Text>
          <Text style={[styles.previewScore, { color: colors.text }]}>{media.score}</Text>
          <Text style={[styles.stateText, { color: colors.textMuted }]}>/10</Text>
          {media.scoreCount != null ? <Text style={[styles.stateText, { color: colors.textMuted }]}>
            ({media.scoreCount})
          </Text> : null}
        </View> : null}
      </View>
    </View>

    {media.genres?.length ? <View style={styles.chipRow}>
      {media.genres.map(genre => <Badge key={genre} label={genre} tone="outline" palette={badges} />)}
    </View> : null}

    <View style={styles.field}>
      <Text style={[styles.groupLabel, { color: colors.textMuted }]}>{copy.synopsis}</Text>
      <Text style={[styles.synopsis, { color: colors.textSecondary }]}>
        {media.synopsis || (media.loading ? copy.loadingDetails : copy.noSynopsis)}
      </Text>
    </View>

    {DETAIL_KEYS.some(key => details[key] && details[key].length !== 0) ? <View style={[styles.details, { borderColor: colors.border }]}>
      <Text style={[styles.groupLabel, { color: colors.textMuted }]}>{copy.details}</Text>
      <DetailRow label={copy.status} value={details.status} colors={colors} />
      <DetailRow label={copy.format} value={details.format} colors={colors} />
      <DetailRow label={copy.episodes} value={details.episodes} colors={colors} />
      <DetailRow label={copy.seasons} value={details.seasons} colors={colors} />
      <DetailRow label={copy.runtime} value={details.runtime} colors={colors} />
      <DetailRow label={copy.volumes} value={details.volumes} colors={colors} />
      <DetailRow label={copy.pages} value={details.pages} colors={colors} />
      <DetailRow label={copy.chapters} value={details.chapters} colors={colors} />
      <DetailRow label={copy.studios} value={(details.studios || []).join(', ')} colors={colors} />
    </View> : null}

    {alreadyInList || alreadyRecommended ? <View style={[styles.notice, { backgroundColor: colors.surfaceStrong }]}>
      <Text style={[styles.noticeText, { color: colors.textMuted }]}>
        {alreadyInList ? copy.alreadyInList : copy.alreadyRecommended}
      </Text>
    </View> : null}
  </View>;
}

/** The browser's version of that step: the shared dialog, with its one action in the footer. */
export function ListItemPreview({ mode = 'add', title, busy = false, labels, palette, onClose, onConfirm, children, ...item }) {
  const copy = mergeLabels(labels);
  const blocked = item.alreadyInList || item.alreadyRecommended;
  return <RatingSheet open title={title} palette={mergePalette(palette)} fitContent
    closeLabel={copy.close} cancelLabel={copy.cancel} onClose={onClose}
    primaryLabel={mode === 'recommend' ? copy.confirmRecommend : copy.add} primaryPendingLabel={copy.adding}
    primaryBusy={busy} onPrimary={blocked ? undefined : onConfirm}>
    <ListItemDetails {...item} palette={palette} labels={labels} />
    {blocked ? null : children}
  </RatingSheet>;
}

const styles = StyleSheet.create({
  scroll: { flex: 1 },
  body: { paddingHorizontal: 16, paddingBottom: 32, gap: 14 },
  controls: { gap: 10 },
  searchField: { minWidth: 0 },
  typeField: { minWidth: 0 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  stateText: { fontSize: 13, lineHeight: 18 },
  empty: { alignItems: 'center', gap: 6, paddingVertical: 32 },
  emptyTitle: { fontSize: 16, fontWeight: '600' },
  more: { alignItems: 'center', gap: 8 },
  previewBody: { gap: 12 },
  previewHeader: { flexDirection: 'row', gap: 12 },
  posterFrame: { width: 84, aspectRatio: 2 / 3, borderRadius: 8, overflow: 'hidden' },
  previewCopy: { flex: 1, minWidth: 0, gap: 2 },
  previewTitle: { fontSize: 17, fontWeight: '700', lineHeight: 22 },
  scoreRow: { flexDirection: 'row', alignItems: 'center', gap: 3, marginTop: 3 },
  scoreStar: { fontSize: 13 },
  previewScore: { fontSize: 14, fontWeight: '700' },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  field: { gap: 6 },
  groupLabel: { fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.5 },
  synopsis: { fontSize: 13, lineHeight: 19 },
  details: { borderTopWidth: 1, paddingTop: 10, gap: 4 },
  detailRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  detailLabel: { fontSize: 12, minWidth: 70 },
  detailValue: { flexShrink: 1, fontSize: 12 },
  notice: { borderRadius: 8, padding: 10 },
  noticeText: { fontSize: 13, fontWeight: '600', textAlign: 'center' },
});
