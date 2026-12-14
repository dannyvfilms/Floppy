// Published reviews (#2449): the browsable list (profile section and the reviews
// page) and the controls on a review's own page. Presentation only; the web
// adapter supplies the palette, navigation, sharing and requests.
import React, { useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { ArtworkImage } from './ArtworkImage';
import { GroupedRow, RowGroup } from './GroupedRows';
import { ReviewShareFields } from './ReviewShareFields';
import { SelectField } from './SelectField';
import { TextField } from './TextField';

const SORTS = {
  newest: (a, b) => (b.date ?? -Infinity) - (a.date ?? -Infinity),
  oldest: (a, b) => (a.date ?? Infinity) - (b.date ?? Infinity),
  highest: (a, b) => (b.score ?? -1) - (a.score ?? -1),
  title: () => 0,
};

export function filterReviews(reviews, { query = '', type = 'all', sort = 'newest' }) {
  const needle = query.trim().toLowerCase();
  return reviews
    .filter(review => (type === 'all' || review.type === type)
      && (!needle || `${review.title} ${review.excerpt}`.toLowerCase().includes(needle)))
    // Title settles every tie, so the order is stable.
    .sort((a, b) => (SORTS[sort] || SORTS.newest)(a, b) || a.title.localeCompare(b.title));
}

function ReviewCard({ review, linkProps, palette }) {
  return <Pressable accessibilityRole="link" {...linkProps?.(review)}
    accessibilityLabel={`${review.title}, ${review.meta}`}
    style={({ hovered, pressed }) => [styles.card, {
      backgroundColor: hovered || pressed ? palette.surfaceStrong : palette.surface }]}>
    <ArtworkImage src={review.image} title={review.title} palette={{ placeholder: palette.surfaceStrong }}
      style={styles.artwork} />
    <View style={styles.cardText}>
      <Text numberOfLines={2} style={[styles.cardTitle, { color: palette.text }]}>{review.title}</Text>
      <Text style={[styles.meta, { color: palette.textMuted }]}>{review.meta}</Text>
      {review.badges.length ? <View style={styles.badges}>
        {review.badges.map(badge => <Text key={badge}
          style={[styles.badge, { color: palette.text, backgroundColor: palette.surfaceStrong }]}>{badge}</Text>)}
      </View> : null}
      {review.excerpt ? <Text numberOfLines={3} style={[styles.excerpt, { color: palette.textSecondary }]}>{review.excerpt}</Text> : null}
    </View>
  </Pressable>;
}

// `linkProps` supplies the platform's way to open a review (web: a real href).
export function ReviewList({ reviews, toolbar = false, emptyTitle, emptyText, labels, palette, linkProps }) {
  const [query, setQuery] = useState('');
  const [type, setType] = useState('all');
  const [sort, setSort] = useState('newest');
  const types = useMemo(() => {
    const seen = new Map(reviews.map(review => [review.type, review.typeLabel]));
    return [{ value: 'all', label: labels.allTypes },
      ...[...seen].map(([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label))];
  }, [reviews, labels.allTypes]);
  // The profile section keeps the server's newest-first order.
  const shown = toolbar ? filterReviews(reviews, { query, type, sort }) : reviews;
  return <View style={styles.list}>
    {toolbar && reviews.length ? <View style={styles.toolbar}>
      <View style={styles.search}><TextField labelHidden label={labels.search} placeholder={labels.search}
        type="search" value={query} onChangeText={setQuery} palette={palette} /></View>
      {types.length > 2 ? <SelectField labelHidden label={labels.type} value={type} options={types}
        palette={palette} onChange={event => setType(event.target.value)} /> : null}
      <SelectField labelHidden label={labels.sort} value={sort} palette={palette}
        options={['newest', 'oldest', 'highest', 'title'].map(value => ({ value, label: labels[value] }))}
        onChange={event => setSort(event.target.value)} />
    </View> : null}
    {shown.length ? <View style={styles.grid}>
      {shown.map(review => <View key={review.id} style={styles.cell}>
        <ReviewCard review={review} linkProps={linkProps} palette={palette} />
      </View>)}
    </View> : <View style={[styles.empty, { backgroundColor: palette.surface }]}>
      <Text accessibilityRole="header" style={[styles.emptyTitle, { color: palette.text }]}>
        {reviews.length ? labels.noMatches : emptyTitle}</Text>
      {!reviews.length ? <Text style={[styles.emptyText, { color: palette.textMuted }]}>{emptyText}</Text> : null}
    </View>}
  </View>;
}

export function ReviewPanel({ owner, shareLabel, onShare, onVisibilityChange, onSpoilersChange,
  onRemove, busy = false, error = '', labels, palette }) {
  const [confirming, setConfirming] = useState(false);
  if (!owner) {
    return onShare ? <View style={styles.panel}>
      <RowGroup palette={palette}>
        <GroupedRow key="share" tone="accent" label={shareLabel} palette={palette} onPress={onShare} />
      </RowGroup>
    </View> : null;
  }
  return <View style={styles.panel}>
    <ReviewShareFields visibility={owner.visibility} spoilers={owner.spoilers} disabled={busy}
      onVisibilityChange={onVisibilityChange} onSpoilersChange={onSpoilersChange} onShare={onShare}
      labels={{ ...labels.share, share: shareLabel }} palette={palette} />
    <RowGroup palette={palette}>
      <GroupedRow key="remove" tone="danger" label={labels.remove} palette={palette}
        onPress={busy ? undefined : () => setConfirming(true)} />
    </RowGroup>
    {error ? <Text accessibilityRole="alert" style={[styles.error, { color: palette.danger }]}>{error}</Text> : null}
    <ConfirmDialog visible={confirming} title={labels.removeTitle} message={labels.removeMessage}
      confirmLabel={labels.remove} cancelLabel={labels.cancel} busy={busy} palette={palette}
      onCancel={() => setConfirming(false)}
      onConfirm={() => { setConfirming(false); onRemove(); }} />
  </View>;
}

const styles = StyleSheet.create({
  list: { gap: 16 },
  toolbar: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8 },
  search: { flexGrow: 1, flexBasis: 220, maxWidth: 360 },
  // Cards share a row while each keeps a readable width; a phone gets one column.
  grid: { flexDirection: 'row', flexWrap: 'wrap', marginHorizontal: -8, rowGap: 16 },
  cell: { flexGrow: 1, flexBasis: 320, maxWidth: 520, paddingHorizontal: 8 },
  card: { flex: 1, flexDirection: 'row', gap: 12, padding: 12, borderRadius: 12 },
  artwork: { width: 64, height: 96, borderRadius: 6 },
  cardText: { flex: 1, minWidth: 0, gap: 4 },
  cardTitle: { fontSize: 16, fontWeight: '600', lineHeight: 21 },
  meta: { fontSize: 12, lineHeight: 17 },
  badges: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  badge: { fontSize: 12, fontWeight: '600', paddingHorizontal: 8, paddingVertical: 2, borderRadius: 6, overflow: 'hidden' },
  excerpt: { fontSize: 14, lineHeight: 20 },
  empty: { alignItems: 'center', gap: 8, padding: 32, borderRadius: 12 },
  emptyTitle: { fontSize: 18, fontWeight: '600', textAlign: 'center' },
  emptyText: { fontSize: 14, lineHeight: 20, textAlign: 'center', maxWidth: 420 },
  panel: { gap: 8, maxWidth: 560 },
  error: { fontSize: 13, paddingHorizontal: 16 },
});
