import React, { useState } from 'react';
import { Text } from 'react-native';
import { NetflixTriage } from '../../../frontend/ui/NetflixTriage';
import { Button } from '../../../frontend/ui/Button';
import { getActiveAuthSession } from '../data/authSession';
import { createNetflixActions } from '../data/netflixTransportCore';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { Screen } from '../components/Screen';
import { renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import { integrationButtonPalette, integrationPalette } from './integrationPalette';

export const surface = {
  id: 'NETFLIX_REVIEW',
  status: 'ported',
  title: 'Netflix review: likely matches and titles to pick',
  where: 'Providers, Netflix, Review plays (web: /import/netflix/pending)',
  note: 'Renders the shared NetflixTriage over /api/v1/imports/netflix/. Matching again and the decision history are in its More actions menu on every platform.',
};

export default function NetflixReviewScreen({ onBack, navigate }) {
  const [transport] = useState(() => {
    const auth = getActiveAuthSession();
    return auth?.request ? createNetflixActions(auth.request) : null;
  });
  const colors = integrationPalette();
  return <Screen title="Netflix review" subtitle="Plays that still need a title." onBack={onBack}>
    {transport ? <NetflixTriage transport={transport} renderSheet={renderBrowseSheet} renderPicker={renderSelectRowPicker}
      palette={{ ...colors, link: colors.link || colors.accent, primary: integrationButtonPalette().primary }} /> : <>
      <Text style={{ color: colors.textMuted }}>Sign in to your Floppy server to review your Netflix plays.</Text>
      <Button label="Sign In" palette={integrationButtonPalette()} onPress={() => navigate?.('Auth')} />
    </>}
  </Screen>;
}
