// Published reviews (#2449): the browsable list (profile section and the reviews
// page) and the controls on a review's own page. Presentation only; the web
// adapter supplies the palette, navigation, sharing and requests.
import React, { useMemo, useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { DropdownHeading, DropdownItem, DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { FilterBar } from './FilterBar';
import { HistoryRow } from './HistoryRow';
import { reviewLabels } from './ReviewShareFields';
import { TextField } from './TextField';

// Ascending comparisons; the filter bar's arrow flips them.
const SORTS = {
  reviewed: (a, b) => (a.date ?? 0) - (b.date ?? 0),
  score: (a, b) => (a.score ?? -1) - (b.score ?? -1),
  title: (a, b) => a.title.localeCompare(b.title),
};

const START = { mediaTypes: [], sort: 'reviewed', direction: 'desc' };

export function filterReviews(reviews, { query = '', mediaTypes = [], sort = 'reviewed', direction = 'desc' }) {
  const needle = query.trim().toLowerCase();
  const compare = SORTS[sort] || SORTS.reviewed;
  const sign = direction === 'asc' ? 1 : -1;
  return reviews
    .filter(review => (!mediaTypes.length || mediaTypes.includes(review.type))
      && (!needle || `${review.title} ${review.excerpt}`.toLowerCase().includes(needle)))
    // Title settles every tie, so the order is stable.
    .sort((a, b) => sign * compare(a, b) || a.title.localeCompare(b.title));
}

export function applyReviewIntent(filters, intent) {
  if (intent.type === 'clear') return START;
  if (intent.type === 'toggle') {
    const chosen = filters.mediaTypes.includes(intent.value)
      ? filters.mediaTypes.filter(value => value !== intent.value) : [...filters.mediaTypes, intent.value];
    return { ...filters, mediaTypes: chosen };
  }
  if (intent.type !== 'set') return filters;
  // Titles read A to Z; dates and ratings start with the newest and highest.
  if (intent.key === 'sort') return { ...filters, sort: intent.value, direction: intent.value === 'title' ? 'asc' : 'desc' };
  return { ...filters, [intent.key]: intent.value };
}

// The same row History uses: artwork, title, two lines of text, then the facts.
function ReviewRow({ review, linkProps, palette }) {
  return <HistoryRow palette={palette} linkProps={linkProps?.(review)} dateLabel={review.meta}
    entry={{ title: review.title, subtitle: review.excerpt || review.spoiler, image: { src: review.image } }} />;
}

// `linkProps` supplies the platform's way to open a review (web: a real href).
export function ReviewList({ reviews, toolbar = false, emptyTitle, emptyText, labels, palette, linkProps }) {
  const [query, setQuery] = useState('');
  const [filters, setFilters] = useState(START);
  const options = useMemo(() => {
    const seen = new Map(reviews.map(review => [review.type, review.typeLabel]));
    return {
      mediaTypes: [...seen].map(([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label)),
      statuses: false,
      sections: [],
      sorts: [{ value: 'reviewed', label: labels.date }, { value: 'score', label: labels.rating },
        { value: 'title', label: labels.title }],
    };
  }, [reviews, labels.date, labels.rating, labels.title]);
  // The profile section keeps the server's newest-first order.
  const shown = toolbar ? filterReviews(reviews, { query, ...filters }) : reviews;
  return <View style={styles.list}>
    {toolbar && reviews.length ? <View style={styles.toolbar}>
      <View style={styles.search}><TextField labelHidden label={labels.search} placeholder={labels.search}
        type="search" value={query} onChangeText={setQuery} palette={palette} /></View>
      <FilterBar variant="toolbar" showClear={false} filters={filters} options={options} palette={palette}
        labels={{ filters: labels.type, sort: labels.sort, mediaType: labels.type, allTypes: labels.allTypes }}
        onChange={intent => setFilters(current => applyReviewIntent(current, intent))} />
    </View> : null}
    {shown.length ? <View>
      {shown.map(review => <ReviewRow key={review.id} review={review} linkProps={linkProps} palette={palette} />)}
    </View> : <View style={[styles.empty, { backgroundColor: palette.surface }]}>
      <Text accessibilityRole="header" style={[styles.emptyTitle, { color: palette.text }]}>
        {reviews.length ? labels.noMatches : emptyTitle}</Text>
      {!reviews.length ? <Text style={[styles.emptyText, { color: palette.textMuted }]}>{emptyText}</Text> : null}
    </View>}
  </View>;
}

// The owner's pull-down menu: who can read it, spoilers, the link and removal.
function ReviewMenu({ owner, busy, onShare, onVisibilityChange, onSpoilersChange, onRemove, copy, labels, palette }) {
  const [anchor, setAnchor] = useState(null);
  const trigger = useRef(null);
  const show = () => trigger.current?.measureInWindow?.((x, y, width, height) => setAnchor({ x, y, width, height }));
  const pick = action => () => { setAnchor(null); action(); };
  return <View ref={trigger}>
    <Button tone="surface" size="lg" icon={actionIcons.ellipsis} accessibilityLabel={labels.more}
      palette={palette} onPress={show} />
    <DropdownMenu open={Boolean(anchor)} anchor={anchor} palette={palette} closeLabel={labels.cancel}
      estimatedHeight={320} onClose={() => setAnchor(null)}>
      <DropdownHeading palette={palette}>{copy.visibility}</DropdownHeading>
      {['private', 'unlisted', 'public'].map(value => <DropdownItem key={value} accessibilityRole="radio" selectionGutter
        label={copy[value]} checked={owner.visibility === value} disabled={busy} palette={palette}
        onPress={pick(() => onVisibilityChange(value))} />)}
      <DropdownSeparator palette={palette} />
      <DropdownItem accessibilityRole="checkbox" selectionGutter label={copy.spoilers} checked={owner.spoilers}
        disabled={busy || owner.visibility === 'private'} palette={palette}
        onPress={pick(() => onSpoilersChange(!owner.spoilers))} />
      <DropdownSeparator palette={palette} />
      {onShare ? <DropdownItem selectionGutter label={copy.share} palette={palette} onPress={pick(onShare)} /> : null}
      <DropdownItem selectionGutter danger label={labels.remove} disabled={busy} palette={palette}
        onPress={pick(onRemove)} />
    </DropdownMenu>
  </View>;
}

// The controls at the top of a review: a "more" menu for its owner, a share button for a reader.
export function ReviewPanel({ owner, status, onShare, onVisibilityChange, onSpoilersChange,
  onRemove, busy = false, error = '', labels, palette }) {
  const [confirming, setConfirming] = useState(false);
  const copy = reviewLabels(labels.share);
  return <View style={styles.panel}>
    <View style={styles.actions}>
      {owner ? <>
        <Text accessibilityLiveRegion="polite" style={[styles.state, { color: palette.textMuted }]}>
          {status || copy[owner.visibility]}</Text>
        <ReviewMenu {...{ owner, busy, onShare, onVisibilityChange, onSpoilersChange, copy, labels, palette }}
          onRemove={() => setConfirming(true)} />
      </> : onShare ? <Button tone="surface" size="lg" icon={actionIcons.share} label={status || copy.share}
        palette={palette} onPress={onShare} /> : null}
    </View>
    {error ? <Text accessibilityRole="alert" style={[styles.error, { color: palette.danger }]}>{error}</Text> : null}
    {owner ? <ConfirmDialog visible={confirming} title={labels.removeTitle} message={labels.removeMessage}
      confirmLabel={labels.remove} cancelLabel={labels.cancel} busy={busy} palette={palette}
      onCancel={() => setConfirming(false)}
      onConfirm={() => { setConfirming(false); onRemove(); }} /> : null}
  </View>;
}

const styles = StyleSheet.create({
  list: { gap: 8, maxWidth: 720 },
  // One line at every width: the search field gives way, the two dropdowns keep their size.
  toolbar: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  search: { flex: 1, minWidth: 0 },
  empty: { alignItems: 'center', gap: 8, padding: 32, borderRadius: 12 },
  emptyTitle: { fontSize: 18, fontWeight: '600', textAlign: 'center' },
  emptyText: { fontSize: 14, lineHeight: 20, textAlign: 'center', maxWidth: 420 },
  panel: { alignItems: 'flex-end', gap: 4 },
  actions: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  state: { fontSize: 13 },
  error: { fontSize: 13, textAlign: 'right' },
});
