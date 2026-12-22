import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { PageState } from '../pages/PageChrome';
import { Button } from './Button';
import { MediaCard } from './MediaCard';
import { ratingCardModel } from './cardModels';
import { COMPARE_GAP as GAP, COMPARE_MIDDLE as MIDDLE, scoreLabel } from './ratingSessionModel';

const MAX = 10;

const heading = (value, palette) => <Text role="heading" aria-level={1} accessibilityLiveRegion="polite"
  style={[styles.question, { color: palette.text }]}>{value}</Text>;

const quiet = palette => ({ ...palette, ghost: { background: 'transparent', pressed: palette.surfaceStrong,
  hovered: palette.surfaceStrong, text: palette.textSecondary, border: 'transparent' } });

/** Where the rating can still land: the whole scale at first, less of it with every answer. */
function Range({ low, high, scale, palette }) {
  const from = low ?? 0;
  const to = high ?? MAX;
  const said = low != null && high != null ? `Between ${scoreLabel(low, scale)} and ${scoreLabel(high, scale)} so far`
    : low != null ? `Above ${scoreLabel(low, scale)} so far`
      : high != null ? `Below ${scoreLabel(high, scale)} so far` : 'Each answer narrows down the rating';
  return <View style={styles.range}>
    <View style={[styles.track, { backgroundColor: palette.surfaceMuted }]}>
      <View style={{ position: 'absolute', top: 0, bottom: 0, left: `${from * 10}%`, width: `${Math.max(to - from, 0.2) * 10}%`,
        borderRadius: 3, backgroundColor: palette.accent }} />
    </View>
    <Text accessibilityLiveRegion="polite" style={[styles.copy, styles.centered, { color: palette.textMuted }]}>{said}</Text>
  </View>;
}

/** Two titles, and a tap on the better one. `size` is the space and shape the session measured. */
export function RatingComparison({ state, text, palette, facts, size }) {
  const { compare, row, scale } = state;
  const wide = size.wide;
  if (compare.status === 'none') {
    return <PageState state="empty" palette={palette} onEmptyAction={() => state.chooseMode('direct')} empty={{
      title: compare.seen.length ? 'Nothing left to compare with' : 'Not enough ratings yet',
      body: compare.seen.length ? 'You have been through every similar title.'
        : 'Rate a few titles like this one first. Then Floppy can compare them.',
      actionLabel: 'Rate it directly',
    }} />;
  }
  if (compare.status === 'error') {
    return <PageState state="error" palette={palette} error={{ title: 'The comparison could not load' }} onRetry={state.retryCompare} />;
  }

  const card = (item, width, options = {}) => <MediaCard variant="grid" readOnly width={width} palette={palette}
    model={ratingCardModel({ ...item, url: null }, { scoreText: options.scoreText })} onOpen={options.onPress} />;

  if (compare.status === 'done') {
    const { lowTitle, highTitle, matchTitle } = compare;
    const around = matchTitle ? [matchTitle, null] : [lowTitle, highTitle];
    const neighbours = around.filter(Boolean).length;
    const main = Math.min(wide ? 240 : 170, size.poster);
    const side = Math.min(wide ? 160 : 96, (size.width - main) / 2 - (wide ? GAP : 10));
    const beside = item => (item ? <View key={item.item_id} style={{ width: side }}>{card(item, side, { scoreText: scoreLabel(item.score, scale) })}</View> : null);
    return <View style={styles.stage}>
      {heading(`That puts ${row.title} at ${scoreLabel(state.score, scale)}`, palette)}
      <Text style={[styles.copy, styles.centered, { color: palette.textSecondary }]}>
        {matchTitle ? `You liked it about as much as ${matchTitle.title}.`
          : neighbours === 2 ? `You liked it more than ${lowTitle.title} and less than ${highTitle.title}.`
            : lowTitle ? `You liked it more than ${lowTitle.title}.` : `You liked it less than ${highTitle.title}.`}
      </Text>
      <View style={[styles.result, { gap: wide ? GAP : 10 }]}>
        {beside(around[0])}
        <View style={{ width: main }}>{card(row, main, { scoreText: scoreLabel(state.score, scale) })}</View>
        {beside(around[1])}
      </View>
    </View>;
  }

  const { anchor } = compare;
  const ready = compare.status === 'asking';
  const side = (item, value, note) => <View style={{ width: size.poster, gap: 10, opacity: ready ? 1 : 0.6 }}>
    {card(item, size.poster, { onPress: ready ? () => state.answer(value) : undefined,
      scoreText: item === row ? '' : scoreLabel(item.score, scale) })}
    <Text numberOfLines={1} style={[styles.copy, styles.centered, { color: palette.textMuted }]}>{note}</Text>
    <Button label={text.pick} accessibilityLabel={`${text.pick}: ${item.title}`} tone="surface" size="lg" width="full"
      palette={palette} disabled={!ready} onPress={() => state.answer(value)} />
  </View>;
  const between = <View style={wide ? styles.middle : styles.below}>
    {[['same', text.same, 'surface', palette], ['skip', text.forget, 'ghost', quiet(palette)]].map(([value, label, tone, colors]) =>
      <Button key={value} label={label} tone={tone} size="lg" width="full" palette={colors} disabled={!ready} onPress={() => state.answer(value)} />)}
    <Range low={compare.low} high={compare.high} scale={scale} palette={palette} />
  </View>;
  return <View style={styles.stage}>
    {heading(text.question, palette)}
    <View style={[styles.pair, { gap: wide ? GAP : 12 }]}>
      {side(row, 'more', facts(row) || ' ')}
      {wide ? between : null}
      {anchor ? side(anchor, 'less', facts(anchor) || ' ')
        : <View style={{ width: size.poster, aspectRatio: 2 / 3, borderRadius: 8, backgroundColor: palette.surfaceMuted }} />}
    </View>
    {wide ? null : between}
  </View>;
}

const styles = StyleSheet.create({
  stage: { alignItems: 'center', gap: 18, minWidth: 0 },
  question: { fontSize: 26, lineHeight: 32, fontWeight: '700', textAlign: 'center' },
  copy: { fontSize: 14, lineHeight: 20 },
  centered: { textAlign: 'center' },
  pair: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'center' },
  middle: { width: MIDDLE, alignSelf: 'center', gap: 6 },
  below: { width: '100%', maxWidth: 420, gap: 4 },
  result: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center' },
  range: { alignSelf: 'stretch', alignItems: 'center', gap: 8, marginTop: 8 },
  track: { width: '100%', maxWidth: 420, height: 6, borderRadius: 3, overflow: 'hidden' },
});
