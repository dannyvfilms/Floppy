import { uiCount, uiLabels, uiMessage, uiText } from './uiText';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { PageState } from '../pages/PageChrome';
import { Button } from './Button';
import { MediaCard } from './MediaCard';
import { ProgressBar } from './ProgressBar';
import { ratingCardModel } from './cardModels';
import {
  COMPARE_GAP as GAP, COMPARE_MIDDLE as MIDDLE, compareConfidence, compareNeighbours, confidenceLabel, scoreLabel,
} from './ratingSessionModel';

const heading = (value, palette) => <Text role="heading" aria-level={1} accessibilityLiveRegion="polite"
  style={[styles.question, { color: palette.text }]}>{value}</Text>;

const confidenceLevels = uiLabels({ Low: 'Low confidence', Medium: 'Medium confidence', High: 'High confidence' });

/** How settled the rating is. It fills a step at a time. */
function Confidence({ state, palette, wide }) {
  const { compare } = state;
  const confidence = compareConfidence(compare);
  const label = compare.asked > 0 ? confidenceLevels[confidenceLabel(confidence)] : uiText('Confidence');
  return <View style={wide ? styles.confidenceWide : styles.confidence}>
    <Text accessibilityLiveRegion="polite" style={[styles.copy, wide ? styles.centered : styles.confidenceLabel, { color: palette.textMuted }]}>{label}</Text>
    <View style={wide ? undefined : styles.bar}>
      <ProgressBar percent={Math.round(confidence * 100)} height={6} label={label} palette={{ ...palette, fill: palette.accent }} />
    </View>
  </View>;
}

/**
 * Two titles, and a tap on the better one. `size` is the space and shape the session measured.
 * `target` is the rating being worked out: it sits between the posters while there is room,
 * and on one line under the confidence bar otherwise.
 */
export function RatingComparison({ state, text, palette, facts, size, target }) {
  const { compare, row, scale } = state;
  const wide = size.wide;
  if (compare.status === 'none') {
    return <View style={styles.stage}>
      <PageState state="empty" palette={palette} onEmptyAction={() => state.chooseMode('direct')} empty={{
        title: compare.seen.length ? uiText('Nothing left to compare with') : uiText('Not enough ratings yet'),
        body: compare.seen.length ? uiText('You have been through every similar title.')
          : uiText('Rate a few titles like this one first. Then Floppy can compare them.'),
        actionLabel: uiText('Rate it directly'),
      }} />
      {target}
    </View>;
  }
  if (compare.status === 'error') {
    return <View style={styles.stage}>
      <PageState state="error" palette={palette} error={{ title: uiText('The comparison could not load') }} onRetry={state.retryCompare} />
      {target}
    </View>;
  }

  const card = (item, width, options = {}) => <MediaCard variant="grid" readOnly width={width} palette={palette}
    model={ratingCardModel({ ...item, url: null }, { scoreText: options.scoreText })} onOpen={options.onPress} />;

  if (compare.status === 'done') {
    const { below, match, above } = compareNeighbours(compare, state.score);
    // A match takes the side that has no title of its own.
    const around = [below || match, above || (below ? match : null)];
    const said = [below && uiMessage('more than %(value_1)s', below.title), match && uiMessage('about as much as %(value_1)s', match.title), above && uiMessage('less than %(value_1)s', above.title)].filter(Boolean);
    const reasons = said.length > 1 ? uiMessage('%(value_1)s and %(value_2)s', said.slice(0, -1).join(', '), said[said.length - 1]) : said[0];
    const main = size.result;
    const side = Math.min(wide ? 160 : 96, (size.width - main) / 2 - (wide ? GAP : 10));
    const beside = item => (item ? <View key={item.item_id} style={{ width: side }}>{card(item, side, { scoreText: scoreLabel(item.score, scale) })}</View> : null);
    return <View style={styles.stage}>
      {heading(uiMessage('That puts %(value_1)s at %(value_2)s', row.title, scoreLabel(state.score, scale)), palette)}
      <Text style={[styles.copy, styles.centered, { color: palette.textSecondary }]}>
        {reasons ? uiMessage('You liked it %(value_1)s.', reasons) : uiText('That fits your answers best.')}
      </Text>
      <Text style={[styles.copy, styles.centered, { color: palette.textMuted }]}>
        {uiMessage('%(value_1)s after %(value_2)s.', confidenceLevels[confidenceLabel(compareConfidence(compare))],
          uiCount('%(count)s answer', '%(count)s answers', compare.asked))}
      </Text>
      <View style={[styles.result, { gap: wide ? GAP : 10 }]}>
        {beside(around[0])}
        <View style={{ width: main }}>{card(row, main, { scoreText: scoreLabel(state.score, scale) })}</View>
        {beside(around[1])}
      </View>
      {target}
    </View>;
  }

  const { anchor } = compare;
  const ready = compare.status === 'asking';
  // The poster is the answer, so a title has one target and no button repeating it.
  const side = (item, value) => <Pressable accessibilityRole="button" accessibilityLabel={`${text[value]}: ${item.title}`}
    disabled={!ready} onPress={() => state.answer(value)}
    style={({ pressed, hovered }) => [styles.side, { width: size.poster, opacity: !ready ? 0.6 : pressed ? 0.75 : hovered ? 0.9 : 1 }]}>
    <View pointerEvents="none" accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
      {card(item, size.poster, { scoreText: item === row ? '' : scoreLabel(item.score, scale) })}
    </View>
    <Text numberOfLines={1} style={[styles.copy, styles.centered, { color: palette.textMuted }]}>{facts(item) || ' '}</Text>
  </Pressable>;
  const other = (label, value) => <View style={wide ? undefined : styles.half}>
    <Button label={label} tone="surface" size="lg" width="full" paddingX={8} disabled={!ready} onPress={() => state.answer(value)} />
  </View>;
  const others = <View style={wide ? styles.column : styles.halves}>{other(text.same, 'same')}{other(text.forget, 'skip')}</View>;
  const confidence = <Confidence state={state} palette={palette} wide={wide} />;
  return <View style={styles.stage}>
    {heading(text.question, palette)}
    <View style={[styles.pair, { gap: wide ? GAP : 12 }]}>
      {side(row, 'more')}
      {wide ? <View style={styles.middle}>{others}{target}{confidence}</View> : null}
      {anchor ? side(anchor, 'less')
        : <View style={{ width: size.poster, aspectRatio: 2 / 3, borderRadius: 8, backgroundColor: palette.surfaceMuted }} />}
    </View>
    {wide ? null : <>{others}{confidence}{target}</>}
  </View>;
}

const styles = StyleSheet.create({
  stage: { alignItems: 'center', gap: 18, minWidth: 0 },
  question: { fontSize: 26, lineHeight: 32, fontWeight: '700', textAlign: 'center' },
  copy: { fontSize: 14, lineHeight: 20 },
  centered: { textAlign: 'center' },
  pair: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'center' },
  side: { gap: 10 },
  middle: { width: MIDDLE, alignSelf: 'center', gap: 24 },
  column: { gap: 12 },
  halves: { flexDirection: 'row', gap: 12, alignSelf: 'stretch' },
  half: { flex: 1, minWidth: 0 },
  result: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center' },
  confidence: { flexDirection: 'row', alignItems: 'center', gap: 12, alignSelf: 'stretch' },
  confidenceLabel: { minWidth: 128 },
  confidenceWide: { gap: 8 },
  bar: { flex: 1, minWidth: 0 },
});
