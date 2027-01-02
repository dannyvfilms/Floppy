import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { PageHeading, PageState } from '../pages/PageChrome';
import { actionIcons } from './actionIcons';
import { Icon } from './Icon';
import { Button } from './Button';
import { MediaCard } from './MediaCard';
import { ProgressBar } from './ProgressBar';
import { textRoles } from './textRoles';
import { navigationButton } from './theme';
import { ratingCardModel } from './cardModels';
import {
  COMPARE_GAP as GAP, compareConfidence, compareNeighbours, confidenceLabel, scoreLabel,
} from './ratingSessionModel';

export function ComparisonConfidence({ compare, palette, inline }) {
  const confidence = compareConfidence(compare);
  const label = compare.asked > 0 ? `${confidenceLabel(confidence)} confidence` : 'Confidence';
  return <View style={[styles.confidence, inline && styles.confidenceInline]}>
    <Text accessibilityLiveRegion="polite" style={[textRoles.secondary, { color: palette.textSecondary }]}>{label}</Text>
    <View style={inline && styles.inlineBar}>
      <ProgressBar percent={Math.round(confidence * 100)} height={6} label={label} palette={{ ...palette, fill: palette.accent }} />
    </View>
  </View>;
}

/** The comparison question and its answers share one stage. The session owns the score and save actions. */
export function RatingComparison({ state, text, palette, facts, size, compact, aside, columnGap }) {
  const { compare, row, scale } = state;
  const wide = size.wide;
  if (compare.status === 'none') {
    return <View style={styles.stage}>
      <PageState state="empty" palette={palette} empty={{
        title: compare.seen.length ? 'Nothing left to compare with' : 'Not enough ratings yet',
        body: compare.seen.length ? 'You have been through every similar title.'
          : 'Rate a few titles like this one first. Then Floppy can compare them.',
      }} />
      <Button label="Rate it directly" tone="surface" onPress={() => state.chooseMode('direct')} />
    </View>;
  }
  if (compare.status === 'error') {
    return <View style={styles.stage}>
      <PageState state="error" palette={palette} error={{ title: 'The comparison could not load' }} onRetry={state.retryCompare} />
    </View>;
  }

  const card = (item, width, scoreText) => <MediaCard variant="grid" readOnly width={width} palette={palette}
    model={ratingCardModel({ ...item, url: null }, { scoreText })} />;

  if (compare.status === 'done') {
    const { below, match, above } = compareNeighbours(compare, state.score);
    // A match takes the side that has no title of its own.
    const around = [below || match, above || (below ? match : null)];
    const said = [below && `more than ${below.title}`, match && `about as much as ${match.title}`, above && `less than ${above.title}`].filter(Boolean);
    const reasons = said.length > 1 ? `${said.slice(0, -1).join(', ')} and ${said[said.length - 1]}` : said[0];
    const main = size.result;
    const side = Math.min(wide ? 160 : 96, (size.width - main) / 2 - (wide ? GAP : 10));
    const beside = item => (item ? <View key={item.item_id} style={{ width: side }}>{card(item, side, scoreLabel(item.score, scale))}</View> : null);
    return <View style={styles.stage}>
      <PageHeading title={`That puts ${row.title} at ${scoreLabel(state.score, scale)}`} palette={palette} titleStyle={textRoles.pageTitle} />
      <Text style={[textRoles.secondary, { color: palette.textSecondary }]}>
        {reasons ? `You liked it ${reasons}.` : 'That fits your answers best.'}
      </Text>
      <Text style={[textRoles.secondary, { color: palette.textMuted }]}>
        {`${confidenceLabel(compareConfidence(compare))} confidence after ${compare.asked} ${compare.asked === 1 ? 'answer' : 'answers'}.`}
      </Text>
      <View style={[styles.result, { gap: wide ? GAP : 10 }]}>
        {beside(around[0])}
        <View style={{ width: main }}>{card(row, main, scoreLabel(state.score, scale))}</View>
        {beside(around[1])}
      </View>
    </View>;
  }

  const { anchor } = compare;
  const ready = compare.status === 'asking';
  // The entire poster is an immediate answer. MediaCard stays read-only so its artwork and title add no separate controls.
  const last = compare.status === 'loading' && compare.answers.at(-1);
  const side = (item, value) => {
    const subtitle = [item.subtitle, facts(item)].filter(Boolean).join(' · ');
    // Keep the choice visible on the outgoing pair while the next title loads.
    const picked = last && last.title.item_id === anchor?.item_id && last.value === value;
    return <Pressable accessibilityRole="button"
      accessibilityLabel={picked ? `Selected: ${item.title}` : `${text[value]}: ${item.title}`}
      accessibilityHint={subtitle || undefined}
      disabled={!ready} onPress={() => state.answer(value)}
      android_ripple={{ color: palette.surfaceHover, foreground: true }}
      style={({ pressed, hovered, focused }) => [styles.side, { width: size.poster },
        !picked && (!ready || pressed || hovered) && { opacity: pressed || !ready ? 0.65 : 0.88 },
        focused && navigationButton.focus]}>
      <View pointerEvents="none" aria-hidden accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
        {card({ ...item, subtitle }, size.poster, item === row ? '' : scoreLabel(item.score, scale))}
        {picked ? <View style={[styles.picked, { backgroundColor: palette.accent }]}>
          <Icon spec={actionIcons.check} size={18} color={palette.accentContrast || palette.accentText} />
        </View> : null}
      </View>
    </Pressable>;
  };
  const other = (label, value) => <View style={styles.half}>
    <Button label={label} tone="surface" size="lg" width="full" paddingX={8} disabled={!ready} onPress={() => state.answer(value)} />
  </View>;
  const gap = wide ? GAP : 12;
  const pair = <View style={[styles.stage, compact && styles.stageCompact, aside && styles.deck]}>
    <View style={[styles.pair, { gap }]}>
      {side(row, 'more')}
      {anchor ? side(anchor, 'less')
        : <View style={{ width: size.poster, aspectRatio: 2 / 3, borderRadius: 8, backgroundColor: palette.surfaceMuted }} />}
    </View>
    <View style={[styles.halves, { width: size.poster * 2 + gap, gap }]}>
      {other(text.same, 'same')}{other(text.forget, 'skip')}
    </View>
  </View>;
  return <View style={[styles.stage, compact && styles.stageCompact]}>
    <View style={[styles.question, aside && { width: size.width }]}>
      <PageHeading title={text.question} palette={palette} titleStyle={[textRoles.pageTitle, styles.centered]} />
    </View>
    {aside ? <View style={[styles.columns, { gap: columnGap }]}>{pair}{aside}</View> : pair}
  </View>;
}

const styles = StyleSheet.create({
  stage: { gap: 16, minWidth: 0 },
  stageCompact: { gap: 12 },
  question: { alignItems: 'center' },
  columns: { flexDirection: 'row', alignItems: 'stretch' },
  deck: { flex: 1, justifyContent: 'space-between' },
  centered: { textAlign: 'center' },
  pair: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'center' },
  side: { gap: 8, borderRadius: 8 },
  picked: { position: 'absolute', top: 8, right: 8, width: 32, height: 32, borderRadius: 16, alignItems: 'center', justifyContent: 'center' },
  halves: { flexDirection: 'row', alignSelf: 'center' },
  half: { flex: 1, minWidth: 0 },
  result: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center' },
  confidence: { gap: 8 },
  confidenceInline: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap' },
  inlineBar: { flex: 1, minWidth: 96 },
});
