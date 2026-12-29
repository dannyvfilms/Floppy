import { uiText } from './uiText';
import React, { useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Chip } from '../settings/Chip';
import { DropdownField, DropdownItem, DropdownMenu } from './DropdownMenu';
import { GroupedRow, groupPalette, useLabelColumn } from './GroupedRows';
import { actionIcons } from './actionIcons';

const SEARCH_HEIGHT = 56;
const ROW_HEIGHT = 37;
const RESULTS_HEIGHT = 220;

// The "With" row: the people picked, and a menu that searches everyone else. An installation may hold any
// number of people, so the menu asks `onSearch(text)` and never lists them all. Props only.
export function PeopleRow({ icon, label, people = [], onChange, onSearch, disabled = false, labels = {}, palette: suppliedPalette }) {
  const palette = groupPalette(suppliedPalette);
  const tagPalette = { ...palette, badgeBackground: palette.surfaceStrong, badgeBorder: palette.surfaceStrong,
    badgeText: palette.text, badgeHover: palette.surfaceMuted || palette.surfaceStrong };
  const columns = useLabelColumn();
  const trigger = useRef(null);
  const [anchor, setAnchor] = useState(null);
  const [query, setQuery] = useState('');
  const [found, setFound] = useState({ query: null, people: [], failed: false });
  const open = Boolean(anchor);
  // The menu keeps the size of its longest list while open, so the search box stays put as results narrow.
  const rows = useRef(1);
  rows.current = open ? Math.max(rows.current, found.people.length) : 1;

  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    const timer = setTimeout(() => {
      Promise.resolve(onSearch(query.trim()))
        .then(results => { if (active) setFound({ query, people: results, failed: false }); })
        .catch(() => { if (active) setFound({ query, people: [], failed: true }); });
    }, query ? 150 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [open, query]);

  function close() { setAnchor(null); setQuery(''); }
  function toggle(person) {
    onChange(people.some(entry => entry.id === person.id)
      ? people.filter(entry => entry.id !== person.id) : [...people, person]);
  }
  const message = found.failed ? (labels.failed || uiText("Couldn't load people.")) : (labels.none || uiText('No one by that name'));

  return <GroupedRow icon={icon} label={label} wrap={!columns} palette={palette}>
    <View style={[styles.value, !columns && styles.trailing]}>
      {people.map(person => <Chip key={person.id} label={person.name} icon={actionIcons.x} pill large disabled={disabled}
        accessibilityLabel={(labels.remove || uiText('Remove %s')).replace('%s', () => person.name)} hitSlop={6}
        palette={tagPalette} onPress={() => toggle(person)} />)}
      <Pressable ref={trigger} accessibilityRole="button" accessibilityLabel={`${label}: ${labels.add || uiText('Add someone')}`}
        accessibilityState={{ expanded: open, disabled }} aria-expanded={open} disabled={disabled} hitSlop={8}
        onPress={() => trigger.current?.measureInWindow((x, y, width, height) => setAnchor({ x, y, width, height,
          // The search field opens the keyboard over the space below, so ask for room for the whole menu.
          minHeight: SEARCH_HEIGHT + RESULTS_HEIGHT }))}
        style={({ pressed }) => [styles.add, pressed && { opacity: 0.7 }]}>
        <Text style={[columns ? styles.addCompact : styles.addText, { color: palette.textMuted }]}>{people.length
          ? (labels.addAnother || uiText('Add')) : (labels.add || uiText('Add someone'))}</Text>
      </Pressable>
    </View>
    {open ? <DropdownMenu open anchor={anchor} align={columns ? 'start' : 'end'} estimatedHeight={SEARCH_HEIGHT + Math.min(RESULTS_HEIGHT, rows.current * ROW_HEIGHT)} preferredWidth={260}
      closeLabel={labels.close || uiText('Close')} palette={palette} onClose={close}
      // One Escape closes this menu only, never the form behind it.
      onRequestClose={close}>
      <DropdownField accessibilityLabel={labels.search || uiText('Search people')} placeholder={labels.search || uiText('Search people')}
        value={query} onChangeText={setQuery} autoFocus autoCapitalize="none" autoCorrect={false} palette={palette}
        onSubmitEditing={() => {
          const first = found.query === query && found.people.find(person => !people.some(entry => entry.id === person.id));
          if (query.trim() && first) { toggle(first); setQuery(''); }
        }} />
      <ScrollView keyboardShouldPersistTaps="handled" style={styles.results}>
        {found.people.map(person => <DropdownItem key={person.id} label={person.name} accessibilityRole="checkbox" selectionGutter
          checked={people.some(entry => entry.id === person.id)} detail={person.recent ? (labels.recent || uiText('Recent')) : undefined}
          numberOfLines={1} palette={palette} onPress={() => toggle(person)} />)}
        {found.query !== null && !found.people.length ? <Text accessibilityLiveRegion="polite"
          style={[styles.empty, { color: palette.textMuted }]}>{message}</Text> : null}
      </ScrollView>
    </DropdownMenu> : null}
  </GroupedRow>;
}

const styles = StyleSheet.create({
  value: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 6, flexShrink: 1, minWidth: 0, paddingVertical: 3 },
  trailing: { justifyContent: 'flex-end', marginLeft: 'auto' },
  add: { minHeight: 28, justifyContent: 'center' },
  addText: { fontSize: 16 },
  addCompact: { fontSize: 14 },
  results: { maxHeight: RESULTS_HEIGHT },
  empty: { fontSize: 14, paddingHorizontal: 16, paddingVertical: 12 },
});
