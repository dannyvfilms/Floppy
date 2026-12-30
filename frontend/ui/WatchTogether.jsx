import { uiLabels } from './uiText';
import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from './Button';
import { Rail } from './Rail';
import { actionIcons } from './actionIcons';
import { GroupNote, GroupedRow, RowGroup } from './GroupedRows';

const LABELS = uiLabels({
  title: 'Watched with you',
  add: 'Add',
  always: 'Always add from %s',
  failed: "Couldn't save your answer.",
  trusted: 'Watching together',
  trustedNote: 'These people can add what you watch together without asking.',
  remove: 'Remove',
});
const named = (text, name) => text.replace('%s', () => name);

// `api` is createWatchTogether(request); each platform supplies its own request.
function useInvitations(api) {
  const [data, setData] = useState({ waiting: [], always: [] });
  useEffect(() => {
    let active = true;
    // Home still works without this card, so a failed load leaves it out.
    api?.invitations().then(next => { if (active) setData(next); }).catch(() => {});
    return () => { active = false; };
  }, [api]);
  return [data, setData];
}

/** Home's row of titles others logged with the viewer, waiting for a yes. Nothing waiting draws nothing.
 * The platform draws the card, so hover buttons, tap-to-reveal and press-and-hold are the ones every card has. */
export function WatchInvitations({ api, palette, itemWidth, RailComponent = Rail, renderCard, onAdded, labels: supplied }) {
  const labels = { ...LABELS, ...supplied };
  const [data, setData] = useInvitations(api);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function answer(entry, accept, always) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await api.answer(entry.id, accept, always);
      // Always also accepts everything else from this person, on the server.
      const settled = row => row.id === entry.id || (always && row.from === entry.from);
      setData(current => ({ ...current, waiting: current.waiting.filter(row => !settled(row)) }));
    } catch (cause) {
      setError(cause?.detail || labels.failed);
    } finally {
      setBusy(false);
      if (accept) onAdded?.();
    }
  }

  if (!data.waiting.length) return null;
  const items = data.waiting.map(entry => ({ id: entry.id, entry, card: { ...entry.card, actions: {
    href: entry.card.href,
    items: [
      { kind: 'button', tone: 'emerald', icon: actionIcons.check, title: labels.add, disabled: busy, run: () => answer(entry, true, false) },
      // Said once, it covers what is already waiting from this person too. Settings turns it off.
      { kind: 'button', tone: 'indigo', icon: actionIcons.users, title: named(labels.always, entry.from), disabled: busy,
        run: () => answer(entry, true, true) },
      { kind: 'button', tone: 'rose', icon: actionIcons.x, title: labels.remove, disabled: busy, run: () => answer(entry, false, false) },
    ],
  } } }));
  return <View style={styles.row}>
    <RailComponent title={labels.title} accessibilityLabel={labels.title} items={items} itemWidth={itemWidth} palette={palette}
      renderItem={item => renderCard(item.card, action => action.run?.())} />
    {error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null}
  </View>;
}

/** Settings: the people whose watches are added without asking. Hidden until there is one. */
export function TrustedPeople({ api, palette, variant, labels: supplied }) {
  const labels = { ...LABELS, ...supplied };
  const [data, setData] = useInvitations(api);
  const [error, setError] = useState('');
  if (!data.always.length) return null;
  function remove(person) {
    setError('');
    api.stopAlways(person.id)
      .then(() => setData(current => ({ ...current, always: current.always.filter(row => row.id !== person.id) })))
      .catch(() => setError(labels.failed));
  }
  return <View style={styles.stack}>
    <RowGroup title={labels.trusted} note={labels.trustedNote} variant={variant} palette={palette}>
      {data.always.map(person => <GroupedRow key={person.id} label={person.name} palette={palette}>
        <Button label={labels.remove} accessibilityLabel={`${labels.remove}: ${person.name}`} tone="surface" size="sm"
          onPress={() => remove(person)} />
      </GroupedRow>)}
    </RowGroup>
    {error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 16, marginBottom: 16 },
  row: { gap: 8 },
});
