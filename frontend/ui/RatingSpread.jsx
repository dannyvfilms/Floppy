import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { RowGroup } from './GroupedRows';
import { scoreLabel } from './ratingSessionModel';
import { TrendBars } from './StatisticsActivity';

/** Your rating distribution, with the other side's faded behind it. Both count the same titles. */
export function RatingSpread({ title, yours, theirs, others, scale, palette }) {
  const [active, setActive] = useState(null);
  // The gold of the rating stars. It only fills bars here, so it needs no darker text shade.
  const color = palette.ratingStar || '#facc15';
  const behind = palette.accent;
  const bars = yours.map((value, index) => {
    const name = scoreLabel(index, scale).replace(/\.0$/, '');
    return { name, short: name, value, behind: theirs[index] || 0,
      accessibilityLabel: `Around ${name}: you ${value}, ${others.toLowerCase()} ${theirs[index] || 0}` };
  });
  const leader = bars.reduce((best, bar, index) => (bar.value > bars[best].value ? index : best), 0);
  const picked = bars[active ?? leader];
  const side = (label, value, tint, faded) => <View style={styles.side}>
    <View style={[styles.dot, { backgroundColor: tint, opacity: faded ? BEHIND : 1 }]} />
    <Text style={[styles.copy, { color: palette.textSecondary }]}>{label} {value}</Text>
  </View>;
  return <RowGroup title={title} palette={palette} variant="inset">
    <View style={styles.body}>
      <View accessibilityLiveRegion="polite" style={styles.readout}>
        <Text style={[styles.copy, styles.around, { color: palette.text }]}>Around {picked.name}</Text>
        {side('You', picked.value, color)}
        {side(others, picked.behind, behind, true)}
      </View>
      <TrendBars bars={bars} leader={leader} active={active} onPick={setActive} color={color} behindColor={behind}
        palette={palette} solid labelWidth={28} labelEvery={slot => (slot < 24 ? 2 : 1)} testID="rating-spread-bar" />
    </View>
  </RowGroup>;
}

// Matches the silhouette TrendBars draws.
const BEHIND = 0.35;

const styles = StyleSheet.create({
  // RowGroup pads the sides.
  body: { paddingVertical: 14, gap: 12 },
  readout: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', columnGap: 14, rowGap: 4 },
  side: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  copy: { fontSize: 13, lineHeight: 18, fontVariant: ['tabular-nums'] },
  around: { fontWeight: '700' },
});
