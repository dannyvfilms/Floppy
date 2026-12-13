import React, { useEffect, useState } from 'react';
import { Text } from 'react-native';
import { ListPeople } from '../../../frontend/ui/ListPeople';
import { Button } from '../../../frontend/ui/Button';
import { createTagsTransport } from '../data/tagsTransport';
import { Screen, Section } from '../components/Screen';
import { palette } from '../theme';

export const surface = {
  id: 'TAG_PEOPLE',
  status: 'ported',
  title: 'People with a tag',
  where: 'Tags page, People chip on a tag',
  note: 'Lists the people the viewer gave one tag (GET /api/v1/tags/{id}/people/) with the same ListPeople grid the custom list page uses. Any tag works, not only Favorites. Loading, empty and error with retry are real states.',
};

export default function TagPeopleScreen({ params, navigate, onBack }) {
  const [transport] = useState(() => createTagsTransport());
  const tagId = params?.tagId;
  const [state, setState] = useState({ mode: 'loading', tag: null, people: [], error: '' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (transport.mode !== 'server') {
      setState({ mode: 'error', tag: null, people: [], error: 'Sign in to see your tags.' });
      return undefined;
    }
    let active = true;
    setState(current => ({ ...current, mode: 'loading', error: '' }));
    transport.loadPeople({ tagId }).then(payload => {
      if (!active) return;
      setState({ mode: 'ready', tag: payload.tag, people: payload.results || [], error: '' });
    }).catch(cause => {
      if (active) setState({ mode: 'error', tag: null, people: [], error: cause?.message || 'People could not load.' });
    });
    return () => { active = false; };
  }, [transport, tagId, attempt]);

  const title = state.tag?.name || 'Tag';
  return <Screen onBack={onBack}>
    {state.mode === 'loading' ? <Section title={title}>
      <Text style={{ color: palette.textSecondary }}>Loading people…</Text>
    </Section> : null}
    {state.mode === 'error' ? <Section title="People could not load">
      <Text style={{ color: palette.textSecondary }}>{state.error}</Text>
      <Button label="Try again" tone="surface" palette={palette} onPress={() => setAttempt(value => value + 1)} />
    </Section> : null}
    {state.mode === 'ready' && !state.people.length ? <Section title={title}>
      <Text style={{ color: palette.textSecondary }}>No people have this tag yet. Add it from a person's page.</Text>
    </Section> : null}
    {state.mode === 'ready' && state.people.length ? <Section title={title}>
      <ListPeople title="People" palette={palette}
        people={state.people}
        onOpen={person => navigate?.('People', { identity: { kind: 'person', source: person.source, personId: person.personId } })} />
    </Section> : null}
  </Screen>;
}
