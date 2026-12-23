import React, { useCallback, useEffect, useState } from 'react';
import { ScrollView } from 'react-native';
import { ArtworkPicker } from '../../../frontend/ui/ArtworkPicker';
import { AdaptivePresentationSheet } from '../components/AdaptivePresentationSheet';
import { pickCoverImage } from '../data/imagePicker';
import { palette as themePalette } from '../theme';

/**
 * The cover sheet of a title and of a list: a photo, a link, or a cover on offer.
 * @param load resolves { current, candidates } when the sheet opens
 * @param save stores { base64 } or { url }
 * @param remove goes back to the automatic cover; leave it out when there is none
 */
export function CoverDialog({ open, load, save, remove, palette, onSaved, onClose }) {
  const [state, setState] = useState({ status: 'loading', current: '', candidates: [] });
  const [selected, setSelected] = useState(null);
  const [url, setUrl] = useState('');
  const [showUrl, setShowUrl] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const reload = useCallback(() => {
    setState(current => ({ ...current, status: 'loading' }));
    load()
      .then(next => setState({ status: 'ready', ...next }))
      .catch(() => setState(current => ({ ...current, status: 'error' })));
  }, [load]);
  useEffect(() => {
    if (!open) return;
    setSelected(null); setUrl(''); setShowUrl(false); setError('');
    reload();
  }, [open, reload]);
  const choose = async () => {
    try {
      const picked = await pickCoverImage();
      if (picked) setSelected({ kind: 'file', uri: picked.uri, base64: picked.base64 });
    } catch {
      setError('That image could not be read.');
    }
  };
  const run = async change => {
    setSaving(true); setError('');
    try {
      await change();
      onSaved();
    } catch (cause) {
      setError(cause?.message || 'The cover could not be saved.');
    } finally {
      setSaving(false);
    }
  };
  const saveSelected = () => run(() => save(selected?.kind === 'file' ? { base64: selected.base64 }
    : { url: selected?.kind === 'candidate' ? selected.image : url.trim() }));
  return <AdaptivePresentationSheet isPresented={!!open} onDismiss={onClose} onClose={onClose}
    title="Cover" titleColor={palette.text} containerColor={themePalette.sidebar}>
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 24 }}>
      <ArtworkPicker
        current={state.current} candidates={state.candidates} candidatesState={state.status}
        selected={selected} url={url} showUrl={showUrl} supportsDrag={false} saving={saving} error={error}
        palette={{ ...palette, radius: 8, radiusSmall: 6, button: palette.button, accentText: palette.accentContrast }}
        onChooseFile={choose} onToggleUrl={() => setShowUrl(value => !value)}
        onUrlChange={value => { setUrl(value); setSelected(value.trim() ? { kind: 'url', uri: value.trim() } : null); }}
        onPickCandidate={candidate => setSelected({ kind: 'candidate', id: candidate.id, uri: candidate.uri, image: candidate.image, title: candidate.title })}
        onReset={() => { setSelected(null); setUrl(''); }}
        onSave={saveSelected} onRemove={remove ? () => run(remove) : undefined} onRetryCandidates={reload} />
    </ScrollView>
  </AdaptivePresentationSheet>;
}
