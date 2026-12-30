import { uiMessage, uiText } from '../ui/uiText.js';
import { useEffect, useState } from 'react';

// State and requests for the Custom Entry form. The caller supplies the transport (native
// signs in with a token, the browser with its cookie session) and renders ManualEntryView.
export function useManualEntryForm(transport) {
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
    }).catch(cause => { if (active) setError(cause?.message || uiText('Could not load the form.')); });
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
      setError(draft.media_type === 'season' ? uiText('Please select a parent TV show from the dropdown') : uiText('Please select a parent Season from the dropdown'));
      return;
    }
    if (draft.media_type === 'music' && !artist.selectedId && !String(draft.new_artist_name || '').trim()) {
      setError(uiText('Select or enter an artist.'));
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
      setMessage(uiMessage("%(value_1)s added successfully.", result.title));
      setDraft({ media_type: 'tv', season_number: '1', episode_number: '1', status: options.default_status });
      setParent({ query: '', selectedId: null, results: [], state: 'idle' });
      setArtist({ query: '', selectedId: null, results: [], state: 'idle' });
      setAlbum({ query: '', selectedId: null, results: [], state: 'idle' });
    } catch (cause) {
      const formErrors = Object.entries(cause?.errors || {})
        .flatMap(([field, messages]) => (Array.isArray(messages) ? messages : [messages]).map(message => `${field}: ${message}`));
      setError(formErrors.join('\n') || cause?.message || uiText('The entry could not be created.'));
    } finally {
      setSaving(false);
    }
  }
  return {
    options, error, message, saving, draft, parent, artist, album,
    retry: () => setAttempt(value => value + 1),
    viewProps: {
      options, draft, onChange: change, parent, artist, album, onSubmit: submit, saving, message, error,
      onParentQuery: query => setParent({ query, selectedId: null, results: [], state: 'idle' }),
      onSelectParent: row => setParent({ query: row.title, selectedId: row.id, results: [], state: 'idle' }),
      onRetryParent: () => setParentAttempt(value => value + 1),
      onArtistQuery: query => setArtist({ query, selectedId: null, results: [], state: 'idle' }),
      onSelectArtist: selectArtist, onRetryArtist: () => setArtistAttempt(value => value + 1),
      onAlbumQuery: query => setAlbum({ query, selectedId: null, results: [], state: 'idle' }),
      onSelectAlbum: row => setAlbum({ query: row.title, selectedId: row.id, results: [], state: 'idle' }),
      onRetryAlbum: () => setAlbumAttempt(value => value + 1),
    },
  };
}
