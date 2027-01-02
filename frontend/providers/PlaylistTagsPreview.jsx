import React, { useEffect, useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { GroupedRow, GroupedSelectRow, RowGroup } from '../ui/GroupedRows';
import { Spinner } from '../ui/Spinner';
import { ToggleChip } from '../ui/ToggleChip';
import { PAGE, TitleDisclosure } from './TitleDisclosure';

// Which songs in the chosen Plex playlists are already in the person's music.
// It only reads. Nothing is asked of Plex until the first button is pressed.
const fill = (text, count) => String(text || '').replace('{count}', count);

export function PlaylistTagsPreview({ model, request, palette }) {
  const labels = model.labels;
  const [opened, setOpened] = useState(false);
  const [servers, setServers] = useState([]);
  const [server, setServer] = useState('');
  const [playlists, setPlaylists] = useState(null);
  const [ticked, setTicked] = useState(new Set());
  const [shown, setShown] = useState(PAGE);
  const [results, setResults] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  // One request at a time; a refusal shows beside the button that made it.
  async function ask(step, values) {
    setBusy(true);
    setError('');
    try {
      const reply = await request(step, values);
      if (!alive.current) return null;
      if (reply?.error || reply?.detail) {
        setError(reply.error || reply.detail);
        return null;
      }
      return reply;
    } catch (reason) {
      if (alive.current) setError(reason?.message || labels.failed);
      return null;
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function start() {
    const reply = await ask('targets');
    if (!reply) return;
    setServers(reply.servers);
    setServer(reply.servers[0]?.value || '');
    setOpened(true);
  }

  // Each step stays on screen and the next appears under it; changing an
  // earlier choice clears what was worked out from it.
  function choose(value) {
    setServer(value);
    setPlaylists(null);
    setResults(null);
    setError('');
  }

  async function load() {
    const reply = await ask('playlists', { machine_identifier: server });
    if (!reply) return;
    setPlaylists(reply.playlists);
    setTicked(new Set());
    setShown(PAGE);
    setResults(null);
  }

  function tick(id, on) {
    setResults(null);
    setTicked(current => {
      const next = new Set(current);
      if (on) next.add(id); else next.delete(id);
      return next;
    });
  }

  async function preview() {
    setResults(null);
    const reply = await ask('preview', { machine_identifier: server, playlists: [...ticked].join(',') });
    if (reply) setResults(reply.playlists);
  }

  const note = (text, color = palette.textMuted) => <Text style={[styles.note, { color }]}>{text}</Text>;
  const action = props => <Button width="full" size="lg" busy={busy} {...props} />;

  return <View style={styles.stack} testID="plex-playlist-tags">
    <RowGroup title={labels.title} palette={palette}>
      {!opened ? <GroupedRow key="start" label={labels.start} chevron palette={palette}
        onPress={busy ? undefined : start} /> : null}
      {opened && servers.length ? <GroupedSelectRow key="server" label={labels.server} palette={palette}
        value={server} options={servers} disabled={busy} onChange={event => choose(event.target.value)} /> : null}
      {opened && !servers.length ? <GroupedRow key="none" multiline label={labels.noServers} palette={palette} /> : null}
    </RowGroup>
    {note(labels.footer)}
    {opened && servers.length && !playlists ? action({ label: labels.load, onPress: load }) : null}
    {playlists && !playlists.length ? note(labels.noPlaylists) : null}
    {playlists?.length ? <>
      <RowGroup title={labels.playlists} palette={palette}>
        {playlists.slice(0, shown).map(playlist => <View key={playlist.id} style={styles.item}>
          <ToggleChip checkbox label={playlist.title} palette={palette} value={ticked.has(playlist.id)}
            help={fill(labels.songs, playlist.count)} onChange={on => tick(playlist.id, on)} />
        </View>)}
        {playlists.length > shown ? <GroupedRow key="more" label={labels.showMore} tone="accent"
          value={String(playlists.length - shown)} palette={palette} onPress={() => setShown(shown + PAGE)} /> : null}
      </RowGroup>
      {action({ label: labels.preview, disabled: !ticked.size, onPress: preview })}
    </> : null}
    {busy ? <View style={styles.waiting} accessibilityLiveRegion="polite">
      <Spinner size={16} color={palette.textMuted} />{note(labels.checking)}
    </View> : null}
    {error ? <Text accessibilityRole="alert" accessibilityLiveRegion="polite"
      style={[styles.note, { color: palette.danger }]}>{error}</Text> : null}
    {results?.map((result, index) => <View key={index} style={styles.stack}>
      <TitleDisclosure title={`${result.title} · ${fill(labels.songs, result.total)}`} label={labels.matched}
        items={result.matched} showEmpty palette={palette} />
      <TitleDisclosure label={labels.unmatched} items={result.unmatched} palette={palette} />
      <TitleDisclosure label={labels.unclear} items={result.unclear} palette={palette} />
    </View>)}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 16, width: '100%', maxWidth: 720, minWidth: 0 },
  note: { fontSize: 13, lineHeight: 18 },
  waiting: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  item: { minHeight: 44, justifyContent: 'center', paddingVertical: 8, flexDirection: 'column' },
});
