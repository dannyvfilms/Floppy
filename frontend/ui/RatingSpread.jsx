import { uiCount, uiMessage, uiText } from './uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { RowGroup } from './GroupedRows';
import { scoreLabel } from './ratingSessionModel';
import { BAR_FADED, Insight, TrendBars } from './StatisticsActivity';

/** One rating distribution, with another as faded bars behind it when there is one to compare.
    `shares` draws each side as a share of its own titles, for sides that count different ones.
    `headline` and `sentence` say what it shows; they default to the most common rating. */
export function RatingSpread({ title, bright, faded, headline, sentence, shares = false, empty, scale, palette }) {
  const [active, setActive] = useState(null);
  if (empty) {
    return <RowGroup title={title} palette={palette} variant="inset">
      <View style={styles.empty}><Text style={[styles.emptyText, { color: palette.textMuted }]}>{empty}</Text></View>
    </RowGroup>;
  }
  const color = palette.ratingStar || '#facc15';
  const sum = side => side.counts.reduce((total, value) => total + value, 0);
  const sized = (side, index) => (shares ? side.counts[index] / (sum(side) || 1) : side.counts[index]);
  const say = index => [bright, faded].filter(Boolean).map(side => `${side.label.toLowerCase()} ${side.counts[index]}${shares ? ` (${Math.round(sized(side, index) * 100)}%)` : ''}`).join(', ');
  const bars = bright.counts.map((_, index) => {
    const name = scoreLabel(index, scale).replace(/\.0$/, '');
    return { name, short: name, value: sized(bright, index), ...(faded ? { behind: sized(faded, index) } : {}), accessibilityLabel: uiMessage('Around %(value_1)s: %(value_2)s', name, say(index)) };
  });
  const leader = bars.reduce((best, bar, index) => (bar.value > bars[best].value ? index : best), 0);
  const total = sum(bright);
  const named = side => (shares ? `${side.label} (${sum(side).toLocaleString(uiText('en-US'))})` : side.label);
  const key = (label, opacity) => <View style={styles.key}>
    <View style={[styles.swatch, { backgroundColor: color, opacity }]} />
    <Text style={[styles.keyText, { color: palette.textSecondary }]}>{label}</Text>
  </View>;
  return <RowGroup title={title} palette={palette} variant="inset">
    <View style={styles.body}>
      <Insight large headline={headline || `${bars[leader].name} / ${scale.max}`} color={palette.light ? '#805600' : color} palette={palette}
        sentence={active != null ? uiMessage('Around %(value_1)s: %(value_2)s.', bars[active].name, say(active))
          : sentence || uiText('Your most common rating.')} />
      <TrendBars bars={bars} leader={leader} active={active} onPick={setActive} color={color}
        solid palette={palette} labelWidth={28} labelEvery={slot => (slot < 24 ? 2 : 1)} testID="rating-spread-bar" />
      <View style={styles.legend}>{key(named(bright), 1)}{faded ? key(named(faded), BAR_FADED) : null}
        {shares ? null : <Text style={[styles.keyText, styles.total, { color: palette.textMuted }]}>{uiCount('%(count)s title', '%(count)s titles', total)}</Text>}
      </View>
    </View>
  </RowGroup>;
}

const styles = StyleSheet.create({
  // RowGroup pads the sides.
  body: { paddingVertical: 14, gap: 14 },
  // As tall as a card with a chart, so a row of cards keeps one height.
  empty: { minHeight: 288, alignItems: 'center', justifyContent: 'center', padding: 16 },
  emptyText: { fontSize: 14, lineHeight: 20, textAlign: 'center' },
  legend: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 14, rowGap: 6 },
  key: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  swatch: { width: 11, height: 11, borderRadius: 3 },
  keyText: { fontSize: 12, lineHeight: 16 },
  total: { marginLeft: 'auto' },
});
