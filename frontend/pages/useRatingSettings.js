import { uiText } from '../ui/uiText.js';
import { useCallback, useEffect, useState } from 'react';
import { draftFromScale, draftPayload, newDraft } from '../ui/ratingScaleModel';
import { setRatingDecimals } from '../ui/ratingPrecision';

// The viewer's rating preferences, edited from the Ratings page on web and
// native through the same `request` the page reads with.

const PREFERENCES = '/api/v1/user/preferences/';
const SCALES = '/api/v1/user/rating-scales/';

// The two ways stars can be read, as the settings menu groups them.
export const ratingPresets = [
  { heading: uiText('Stars'), options: [{ value: '10', label: uiText('1-10 (Stars)') }, { value: '5', label: uiText('1-5 (Stars)') }] },
  { heading: uiText('Decimals'), options: [{ value: '10d', label: uiText('1-10 (Decimals)') }, { value: '5d', label: uiText('1-5 (Decimals)') }] },
];
export const ratingsOff = { value: '0', label: uiText('Disabled') };

export function selectedScale(preferences) {
  if (!preferences) return '';
  if (preferences.custom_rating_scale) return `custom:${preferences.custom_rating_scale}`;
  const scale = String(preferences.rating_scale);
  return scale !== '0' && preferences.rating_decimals ? `${scale}d` : scale;
}

export function scalePatch(value) {
  if (value.startsWith('custom:')) return { custom_rating_scale: value.slice('custom:'.length) };
  // Naming a built-in scale also drops the custom one on the server.
  if (value === '0') return { rating_scale: '0' };
  return { rating_scale: value.replace('d', ''), rating_decimals: value.endsWith('d') };
}

export function useRatingSettings({ request, onChange }) {
  const [preferences, setPreferences] = useState(null);
  const [draft, setDraft] = useState(null);
  const [pendingAction, setPendingAction] = useState(null);
  const [scaleError, setScaleError] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    const { preferences: next } = await request(PREFERENCES);
    setPreferences(next);
    setRatingDecimals(next.rating_decimals);
    return next;
  }, [request]);
  useEffect(() => { load().catch(() => {}); }, [load]);

  const apply = useCallback(async value => {
    setError('');
    try {
      await request(PREFERENCES, { method: 'PATCH', body: scalePatch(value) });
      await load();
      onChange?.();
    } catch (cause) {
      setError(cause?.message || uiText('Your rating scale could not be saved.'));
    }
  }, [request, load, onChange]);

  async function change(action, run, failure) {
    setPendingAction(action);
    setScaleError('');
    try {
      await run();
      await load();
      onChange?.();
      setDraft(null);
    } catch (cause) {
      setScaleError(cause?.message || failure);
    } finally {
      setPendingAction(null);
    }
  }

  const scales = preferences?.rating_scales || [];
  const selected = selectedScale(preferences);
  const chosen = scales.find(scale => `custom:${scale.id}` === selected);
  const edit = scale => { setScaleError(''); setDraft(scale ? draftFromScale(scale) : newDraft()); };

  return {
    ready: Boolean(preferences),
    selected,
    groups: ratingPresets,
    custom: scales.map(scale => ({ value: `custom:${scale.id}`, label: scale.name })),
    off: ratingsOff,
    select: apply,
    create: () => edit(null),
    edit: chosen ? () => edit(chosen) : null,
    error,
    editor: {
      open: Boolean(draft),
      draft,
      onChange: setDraft,
      onClose: () => setDraft(null),
      pendingAction,
      error: scaleError,
      onSave: next => change('save', async () => {
        const saved = await request(next.id ? `${SCALES}${next.id}/` : SCALES,
          { method: next.id ? 'PUT' : 'POST', body: draftPayload(next) });
        // A newly created scale becomes the one in use.
        if (!next.id) await request(PREFERENCES, { method: 'PATCH', body: { custom_rating_scale: saved.id } });
      }, uiText('The rating scale could not be saved.')),
      onDelete: () => change('delete', () => request(`${SCALES}${draft.id}/`, { method: 'DELETE' }),
        uiText('The rating scale could not be deleted.')),
    },
  };
}
