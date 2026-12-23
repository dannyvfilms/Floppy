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

/** Passes on the title being compared with, not on the one being rated. The session places it on a phone. */
export function ForgetAnswer({ state, text, palette, width }) {
  return <Button label={text.forget} tone="ghost" size="lg" width={width} palette={quiet(palette)}
    disabled={state.compare.status !== 'asking'} onPress={() => state.answer('skip')} />;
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
  // Three answers share one line on a phone.
  const answerPadding = wide ? undefined : 8;
  const pick = (item, value) => <Button label={text[value]} accessibilityLabel={`${text[value]}: ${item.title}`} tone="surface" size="lg"
    width="full" paddingX={answerPadding} palette={palette} disabled={!ready} onPress={() => state.answer(value)} />;
  const side = (item, value, note) => <View style={{ width: size.poster, gap: 10, opacity: ready ? 1 : 0.6 }}>
    {card(item, size.poster, { onPress: ready ? () => state.answer(value) : undefined,
      scoreText: item === row ? '' : scoreLabel(item.score, scale) })}
    <Text numberOfLines={1} style={[styles.copy, styles.centered, { color: palette.textMuted }]}>{note}</Text>
    {wide ? pick(item, value) : null}
  </View>;
  const same = <Button label={text.same} tone="surface" size="lg" width="full" paddingX={answerPadding} palette={palette}
    disabled={!ready} onPress={() => state.answer('same')} />;
  const range = <Range low={compare.low} high={compare.high} scale={scale} palette={palette} />;
  return <View style={styles.stage}>
    {heading(text.question, palette)}
    <View style={[styles.pair, { gap: wide ? GAP : 12 }]}>
      {side(row, 'more', facts(row) || ' ')}
      {wide ? <View style={styles.middle}>
        {same}
        <ForgetAnswer state={state} text={text} palette={palette} width="full" />
        {range}
      </View> : null}
      {anchor ? side(anchor, 'less', facts(anchor) || ' ')
        : <View style={{ width: size.poster, aspectRatio: 2 / 3, borderRadius: 8, backgroundColor: palette.surfaceMuted }} />}
    </View>
    {wide ? null : <View style={styles.below}>
      {/* The three answers in the order they sit on screen, on one line. */}
      <View style={styles.answers}>
        <View style={styles.answer}>{pick(row, 'more')}</View>
        <View style={styles.answerSame}>{same}</View>
        <View style={styles.answer}>{anchor ? pick(anchor, 'less') : null}</View>
      </View>
      {range}
    </View>}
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
  answers: { flexDirection: 'row', gap: 8 },
  answer: { flex: 1, minWidth: 0 },
  answerSame: { flexShrink: 0 },
  result: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center' },
  range: { alignSelf: 'stretch', alignItems: 'center', gap: 8, marginTop: 8 },
  track: { width: '100%', maxWidth: 420, height: 6, borderRadius: 3, overflow: 'hidden' },
});
