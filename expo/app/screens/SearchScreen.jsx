import React, { useEffect, useMemo, useState } from 'react';
import { Text } from 'react-native';
import { SearchPageView } from '../../../frontend/pages/SearchPageView';
import { ManualEntryView } from '../../../frontend/pages/ManualEntryView';
import { Button } from '../../../frontend/ui/Button';
import { Screen } from '../components/Screen';
import { palette } from '../theme';
import { createSearchTransport } from '../data/searchTransport';
import { renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import SearchResultsSlot from '../surfaces/SearchResultsSlot';

// The web page has no search field of its own: the header search (ShellSlot)
// submits here with `query` and `mediaType`, so the page only renders results.
// It opens empty until a query arrives in the route params.
function CreateEntry() {
  const transport = useMemo(() => createSearchTransport(), []);
  const [options, setOptions] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState({ media_type: 'tv', season_number: '1', episode_number: '1', status: 'Planning' });
  const [parent, setParent] = useState({ query: '', selectedId: null, results: [], state: 'idle' });
  const [artist, setArtist] = useState({ query: '', selectedId: null, results: [], state: 'idle' });
  const [album, setAlbum] = useState({ query: '', selectedId: null, results: [], state: 'idle' });
  const [parentAttempt, setParentAttempt] = useState(0);
  const [artistAttempt, setArtistAttempt] = useState(0);
  const [albumAttempt, setAlbumAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setError('');
    transport.loadManualOptions().then(value => {
      if (!active) return;
      setOptions(value);
      setDraft(current => ({ ...current, status: value.default_status }));
    }).catch(cause => { if (active) setError(cause?.message || 'Could not load the form.'); });
    return () => { active = false; };
  }, [transport, attempt]);
  useEffect(() => {
    if (!['season', 'episode'].includes(draft.media_type) || parent.selectedId || parent.query.trim().length < 2) return undefined;
    let active = true;
    const timer = setTimeout(() => {
      setParent(current => ({ ...current, state: 'loading' }));
      transport.loadParents({ kind: draft.media_type === 'season' ? 'tv' : 'season', query: parent.query }).then(value => {
        if (active) setParent(current => ({ ...current, state: 'ready', results: value.results || [] }));
      }).catch(() => { if (active) setParent(current => ({ ...current, state: 'error', results: [] })); });
    }, 300);
    return () => { active = false; clearTimeout(timer); };
  }, [transport, draft.media_type, parent.query, parent.selectedId, parentAttempt]);
  useEffect(() => {
    if (draft.media_type !== 'music' || artist.selectedId || artist.query.trim().length < 2) return undefined;
    let active = true;
    const timer = setTimeout(() => {
      setArtist(current => ({ ...current, state: 'loading' }));
      transport.loadParents({ kind: 'artist', query: artist.query }).then(value => {
        if (active) setArtist(current => ({ ...current, state: 'ready', results: value.results || [] }));
      }).catch(() => { if (active) setArtist(current => ({ ...current, state: 'error', results: [] })); });
    }, 300);
    return () => { active = false; clearTimeout(timer); };
  }, [transport, draft.media_type, artist.query, artist.selectedId, artistAttempt]);
  useEffect(() => {
    if (draft.media_type !== 'music' || album.selectedId || album.query.trim().length < 2) return undefined;
    let active = true;
    const timer = setTimeout(() => {
      setAlbum(current => ({ ...current, state: 'loading' }));
      transport.loadParents({ kind: 'album', query: album.query, artistId: artist.selectedId }).then(value => {
        if (active) setAlbum(current => ({ ...current, state: 'ready', results: value.results || [] }));
      }).catch(() => { if (active) setAlbum(current => ({ ...current, state: 'error', results: [] })); });
    }, 300);
    return () => { active = false; clearTimeout(timer); };
  }, [transport, draft.media_type, album.query, album.selectedId, artist.selectedId, albumAttempt]);
  function change(name, value) {
    setDraft(current => ({ ...current, [name]: value }));
    if (name === 'media_type') {
      setParent({ query: '', selectedId: null, results: [], state: 'idle' });
      setArtist({ query: '', selectedId: null, results: [], state: 'idle' });
      setAlbum({ query: '', selectedId: null, results: [], state: 'idle' });
    }
    setError('');
    setMessage('');
  }
  function selectArtist(row) {
    setArtist({ query: row.title, selectedId: row.id, results: [], state: 'idle' });
    setAlbum({ query: '', selectedId: null, results: [], state: 'idle' });
  }
  async function submit() {
    if (['season', 'episode'].includes(draft.media_type) && !parent.selectedId) {
      setError(draft.media_type === 'season' ? 'Please select a parent TV show from the dropdown' : 'Please select a parent Season from the dropdown');
      return;
    }
    if (draft.media_type === 'music' && !artist.selectedId && !String(draft.new_artist_name || '').trim()) {
      setError('Select or enter an artist.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const result = await transport.createManualEntry({ ...draft,
        ...(draft.media_type === 'season' ? { parent_tv: parent.selectedId } : {}),
        ...(draft.media_type === 'episode' ? { parent_season: parent.selectedId } : {}),
        ...(draft.media_type === 'music' ? {
          parent_artist: artist.selectedId || '',
          new_artist_name: artist.selectedId ? '' : draft.new_artist_name,
          parent_album: album.selectedId || '',
          new_album_title: album.selectedId ? '' : draft.new_album_title,
          track_number: draft.track_number || '',
          disc_number: draft.disc_number || '',
        } : {}) });
      setMessage(`${result.title} added successfully.`);
      setDraft({ media_type: 'tv', season_number: '1', episode_number: '1', status: options.default_status });
      setParent({ query: '', selectedId: null, results: [], state: 'idle' });
      setArtist({ query: '', selectedId: null, results: [], state: 'idle' });
      setAlbum({ query: '', selectedId: null, results: [], state: 'idle' });
    } catch (cause) {
      const formErrors = Object.entries(cause?.errors || {})
        .flatMap(([field, messages]) => (Array.isArray(messages) ? messages : [messages]).map(message => `${field}: ${message}`));
      setError(formErrors.join('\n') || cause?.message || 'The entry could not be created.');
    } finally {
      setSaving(false);
    }
  }
  if (!options) return <>
    <Text style={{ color: palette.textMuted }}>{error || 'Loading...'}</Text>
    {error ? <Button label="Try again" onPress={() => setAttempt(value => value + 1)} /> : null}
  </>;
  return <ManualEntryView palette={palette} options={options} renderPicker={renderSelectRowPicker} draft={draft} onChange={change}
    parent={parent} onParentQuery={query => setParent({ query, selectedId: null, results: [], state: 'idle' })}
    onSelectParent={row => setParent({ query: row.title, selectedId: row.id, results: [], state: 'idle' })}
    onRetryParent={() => setParentAttempt(value => value + 1)}
    artist={artist} onArtistQuery={query => setArtist({ query, selectedId: null, results: [], state: 'idle' })}
    onSelectArtist={selectArtist} onRetryArtist={() => setArtistAttempt(value => value + 1)}
    album={album} onAlbumQuery={query => setAlbum({ query, selectedId: null, results: [], state: 'idle' })}
    onSelectAlbum={row => setAlbum({ query: row.title, selectedId: row.id, results: [], state: 'idle' })}
    onRetryAlbum={() => setAlbumAttempt(value => value + 1)}
    onSubmit={submit}
    saving={saving} message={message} error={error} />;
}

export default function SearchScreen({ params, navigate }) {
  return <Screen chrome={false}>
    {params?.createEntry ? <CreateEntry /> : <SearchPageView
      results={<SearchResultsSlot
        query={params?.query || ''}
        mediaType={params?.mediaType || 'all'}
        navigate={navigate}
        focusRowId={params?.gridRow || ''}
        onFocusRow={row => navigate('Search', {
          query: params?.query || '', mediaType: params?.mediaType || 'all', ...(row ? { gridRow: String(row.rowId) } : {}),
        })}
        onOpenDetail={card => navigate('Detail', { item: card })}
      />}
    />}
  </Screen>;
}
