import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { PageState } from '../pages/PageChrome';
import { Button } from './Button';
import { MediaCard } from './MediaCard';
import { ProgressBar } from './ProgressBar';
import { ratingCardModel } from './cardModels';
import {
  COMPARE_GAP as GAP, COMPARE_MIDDLE as MIDDLE, compareConfidence, compareNeighbours, compareSuggestion, confidenceLabel, scoreLabel,
} from './ratingSessionModel';

const heading = (value, palette) => <Text role="heading" aria-level={1} accessibilityLiveRegion="polite"
  style={[styles.question, { color: palette.text }]}>{value}</Text>;

const quiet = palette => ({ ...palette, ghost: { background: 'transparent', pressed: palette.surfaceStrong,
  hovered: palette.surfaceStrong, text: palette.textSecondary, border: 'transparent' } });

/** How settled the rating is. It fills a step at a time, and the rating so far can be used at any point. */
function Confidence({ state, text, palette, wide }) {
  const { compare, scale } = state;
  const started = compare.asked > 0;
  const confidence = compareConfidence(compare);
  const label = started ? `${confidenceLabel(confidence)} confidence` : 'Confidence';
  const said = <Text accessibilityLiveRegion="polite" style={[styles.copy, wide && styles.centered, { color: palette.textMuted }]}>{label}</Text>;
  const bar = <ProgressBar percent={Math.round(confidence * 100)} height={6} label={label} palette={{ ...palette, fill: palette.accent }} />;
  const use = <Button label={started ? text.useScore(scoreLabel(compareSuggestion(compare, scale), scale)) : text.useRating} tone="surface"
    width={wide ? 'full' : undefined} palette={palette} disabled={!started || compare.status !== 'asking'} onPress={state.settleNow} />;
  return <View style={styles.confidence}>
    {wide ? <>{said}{bar}{use}</> : <>{bar}<View style={styles.confidenceRow}>{said}{use}</View></>}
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
    const { below, match, above } = compareNeighbours(compare, state.score);
    // A match takes the side that has no title of its own.
    const around = [below || match, above || (below ? match : null)];
    const said = [below && `more than ${below.title}`, match && `about as much as ${match.title}`, above && `less than ${above.title}`].filter(Boolean);
    const reasons = said.length > 1 ? `${said.slice(0, -1).join(', ')} and ${said[said.length - 1]}` : said[0];
    const main = Math.min(wide ? 240 : 170, size.poster);
    const side = Math.min(wide ? 160 : 96, (size.width - main) / 2 - (wide ? GAP : 10));
    const beside = item => (item ? <View key={item.item_id} style={{ width: side }}>{card(item, side, { scoreText: scoreLabel(item.score, scale) })}</View> : null);
    return <View style={styles.stage}>
      {heading(`That puts ${row.title} at ${scoreLabel(state.score, scale)}`, palette)}
      <Text style={[styles.copy, styles.centered, { color: palette.textSecondary }]}>
        {reasons ? `You liked it ${reasons}.` : 'That fits your answers best.'}
      </Text>
      <Text style={[styles.copy, styles.centered, { color: palette.textMuted }]}>
        {`${confidenceLabel(compareConfidence(compare))} confidence after ${compare.asked} ${compare.asked === 1 ? 'answer' : 'answers'}.`}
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
  const confidence = <Confidence state={state} text={text} palette={palette} wide={wide} />;
  return <View style={styles.stage}>
    {heading(text.question, palette)}
    <View style={[styles.pair, { gap: wide ? GAP : 12 }]}>
      {side(row, 'more', facts(row) || ' ')}
      {wide ? <View style={styles.middle}>
        {same}
        <ForgetAnswer state={state} text={text} palette={palette} width="full" />
        {confidence}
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
      {confidence}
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
  confidence: { alignSelf: 'stretch', gap: 8, marginTop: 8 },
  confidenceRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
});
