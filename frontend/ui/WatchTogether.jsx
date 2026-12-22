import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from './Button';
import { IconButton } from './IconButton';
import { actionIcons } from './actionIcons';
import { GroupNote, GroupedRow, GroupedSwitchRow, RowGroup, groupPalette } from './GroupedRows';
import { groupInvitations, invitationDetail } from './watchTogetherApi';

const LABELS = {
  title: '%s watched with you',
  add: 'Add',
  decline: 'Decline',
  always: 'Always add from %s',
  failed: "Couldn't save your answer.",
  trusted: 'Watching together',
  trustedNote: 'These people can add what you watch together without asking.',
  remove: 'Remove',
};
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

/** Home's prompt: what others logged with the viewer, waiting for a yes. Nothing waiting draws nothing. */
export function WatchInvitations({ api, palette, variant, onAdded, labels: supplied }) {
  const labels = { ...LABELS, ...supplied };
  const [data, setData] = useInvitations(api);
  const [always, setAlways] = useState({});
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState('');

  async function answer(entry, accept) {
    setBusy(entry.id);
    setError('');
    try {
      await api.answer(entry.id, accept, accept && Boolean(always[entry.from]));
      setData(current => ({ ...current, waiting: current.waiting.filter(row => row.id !== entry.id) }));
      if (accept) onAdded?.(entry);
    } catch (cause) {
      setError(cause?.detail || labels.failed);
    } finally {
      setBusy(null);
    }
  }

  const colors = groupPalette(palette);
  const quiet = { ...colors, surface: 'transparent', surfaceHover: colors.surfaceStrong, text: colors.textMuted };
  const groups = groupInvitations(data.waiting);
  if (!groups.length) return null;
  return <View style={styles.stack}>
    {groups.map(group => <RowGroup key={group.from} title={named(labels.title, group.from)} variant={variant} palette={palette}>
      {group.entries.map(entry => <GroupedRow key={entry.id} label={entry.title} detail={invitationDetail(entry)} wrap palette={palette}>
        <View style={styles.actions}>
          <IconButton icon={actionIcons.x} label={`${labels.decline}: ${entry.title}`}
            disabled={busy !== null} palette={quiet} onPress={() => answer(entry, false)} />
          <Button label={labels.add} accessibilityLabel={`${labels.add}: ${entry.title}`} size="sm" busy={busy === entry.id}
            disabled={busy !== null} palette={palette} onPress={() => answer(entry, true)} />
        </View>
      </GroupedRow>)}
      <GroupedSwitchRow key="always" label={named(labels.always, group.from)} value={Boolean(always[group.from])}
        disabled={busy !== null} palette={palette} onValueChange={next => setAlways(current => ({ ...current, [group.from]: next }))} />
    </RowGroup>)}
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
          palette={palette} onPress={() => remove(person)} />
      </GroupedRow>)}
    </RowGroup>
    {error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 16, marginBottom: 16 },
  actions: { flexDirection: 'row', gap: 8, marginLeft: 'auto', alignItems: 'center' },
});
