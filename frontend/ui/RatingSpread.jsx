import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { RowGroup } from './GroupedRows';
import { scoreLabel } from './ratingSessionModel';
import { BAR_FADED, Insight, TrendBars } from './StatisticsActivity';

/** One rating distribution, with another as faded bars behind it when there is one to compare.
    `headline` and `sentence` say what it shows; they default to the most common rating. */
export function RatingSpread({ title, bright, faded, headline, sentence, empty, scale, palette }) {
  const [active, setActive] = useState(null);
  if (empty) {
    return <RowGroup title={title} palette={palette} variant="inset">
      <View style={styles.empty}><Text style={[styles.emptyText, { color: palette.textMuted }]}>{empty}</Text></View>
    </RowGroup>;
  }
  const color = palette.ratingStar || '#facc15';
  const say = index => [bright, faded].filter(Boolean).map(side => `${side.label.toLowerCase()} ${side.counts[index]}`).join(', ');
  const bars = bright.counts.map((value, index) => {
    const name = scoreLabel(index, scale).replace(/\.0$/, '');
    return { name, short: name, value, ...(faded ? { behind: faded.counts[index] } : {}), accessibilityLabel: `Around ${name}: ${say(index)}` };
  });
  const leader = bars.reduce((best, bar, index) => (bar.value > bars[best].value ? index : best), 0);
  const total = bright.counts.reduce((sum, value) => sum + value, 0);
  const key = (label, opacity) => <View style={styles.key}>
    <View style={[styles.swatch, { backgroundColor: color, opacity }]} />
    <Text style={[styles.keyText, { color: palette.textSecondary }]}>{label}</Text>
  </View>;
  return <RowGroup title={title} palette={palette} variant="inset">
    <View style={styles.body}>
      <Insight large headline={headline || `${bars[leader].name} / ${scale.max}`} color={palette.light ? '#805600' : color} palette={palette}
        sentence={active != null ? `Around ${bars[active].name}: ${say(active)}.`
          : sentence || 'Your most common rating.'} />
      <TrendBars bars={bars} leader={leader} active={active} onPick={setActive} color={color}
        solid palette={palette} labelWidth={28} labelEvery={slot => (slot < 24 ? 2 : 1)} testID="rating-spread-bar" />
      <View style={styles.legend}>{key(bright.label, 1)}{faded ? key(faded.label, BAR_FADED) : null}
        <Text style={[styles.keyText, styles.total, { color: palette.textMuted }]}>{`${total} ${total === 1 ? 'title' : 'titles'}`}</Text>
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
