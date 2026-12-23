import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { RowGroup } from './GroupedRows';
import { scoreLabel } from './ratingSessionModel';
import { BAR_FADED, Insight, TrendBars } from './StatisticsActivity';

const titles = value => `${value} ${value === 1 ? 'title' : 'titles'}`;

/** Your rating distribution, with the other side's as faded bars behind it. Both count the same titles. */
export function RatingSpread({ title, yours, theirs, others, scale, palette }) {
  const [active, setActive] = useState(null);
  const color = palette.ratingStar || '#facc15';
  const bars = yours.map((value, index) => {
    const name = scoreLabel(index, scale).replace(/\.0$/, '');
    return { name, short: name, value, behind: theirs[index] || 0,
      accessibilityLabel: `Around ${name}: you ${value}, ${others.toLowerCase()} ${theirs[index] || 0}` };
  });
  const leader = bars.reduce((best, bar, index) => (bar.value > bars[best].value ? index : best), 0);
  const picked = bars[active];
  const key = (label, opacity) => <View style={styles.key}>
    <View style={[styles.swatch, { backgroundColor: color, opacity }]} />
    <Text style={[styles.keyText, { color: palette.textSecondary }]}>{label}</Text>
  </View>;
  return <RowGroup title={title} palette={palette} variant="inset">
    <View style={styles.body}>
      <Insight large headline={`${bars[leader].name} / ${scale.max}`} color={palette.light ? '#805600' : color} palette={palette}
        sentence={picked ? `Around ${picked.name}: you ${picked.value}, ${others.toLowerCase()} ${picked.behind}.`
          : `Your most common rating, with ${titles(bars[leader].value)}.`} />
      <TrendBars bars={bars} leader={leader} active={active} onPick={setActive} color={color}
        palette={palette} labelWidth={28} labelEvery={slot => (slot < 24 ? 2 : 1)} testID="rating-spread-bar" />
      <View style={styles.legend}>{key('You', 1)}{key(others, BAR_FADED)}</View>
    </View>
  </RowGroup>;
}

const styles = StyleSheet.create({
  // RowGroup pads the sides.
  body: { paddingVertical: 14, gap: 14 },
  legend: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 14, rowGap: 6 },
  key: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  swatch: { width: 11, height: 11, borderRadius: 3 },
  keyText: { fontSize: 12, lineHeight: 16 },
});
