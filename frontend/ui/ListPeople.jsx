import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { PersonCard } from './People';
import { theme } from './theme';

// People under a list's media or a tag's people: the same person cards and the same measured grid as a
// person's credits (auto-fill columns at least 150 wide, 16 apart), under a heading with the count.
const MIN_WIDTH = 150;
const GAP = 16;

/** Props only: the platform adapter supplies navigation. */
export function ListPeople({ people = [], title = 'People', palette = {}, onOpen }) {
  const [width, setWidth] = useState(0);
  if (!people.length) return null;
  const columns = Math.max(1, Math.floor((width + GAP) / (MIN_WIDTH + GAP)));
  const cardWidth = width ? (width - GAP * (columns - 1)) / columns : 0;
  return <View style={styles.root} accessibilityRole="summary">
    <View style={styles.heading}>
      <Text role="heading" aria-level={2} style={[styles.title, { color: palette.text || theme.text }]}>{title}</Text>
      <Text style={[styles.count, { color: palette.textMuted || theme.textMuted }]}>{people.length}</Text>
    </View>
    <View style={styles.grid} onLayout={event => setWidth(event.nativeEvent.layout.width)}>
      {cardWidth ? people.map(person => <View key={person.id} style={{ width: cardWidth }}>
        <PersonCard person={{ ...person, subtitle: person.department }} palette={palette}
          onOpen={onOpen ? () => onOpen(person) : undefined} />
      </View>) : null}
    </View>
  </View>;
}

const styles = StyleSheet.create({
  root: { marginTop: 32, gap: 16 },
  heading: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: 12 },
  title: { fontSize: 20, fontWeight: '600' },
  count: { fontSize: 14 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: GAP },
});
