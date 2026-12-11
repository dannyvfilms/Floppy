import React, { useState } from 'react';
import { Text } from 'react-native';
import { NetflixTriage } from '../../../frontend/ui/NetflixTriage';
import { Button } from '../../../frontend/ui/Button';
import { getActiveAuthSession } from '../data/authSession';
import { createNetflixActions } from '../data/netflixTransportCore';
import { Screen } from '../components/Screen';
import { palette } from '../theme';
import { integrationButtonPalette, integrationPalette } from './integrationPalette';

export const surface = {
  id: 'NETFLIX_REVIEW',
  status: 'ported',
  title: 'Netflix review: parked rows grouped by show',
  where: 'Providers, Netflix, Review unmatched rows (web: /import/netflix/pending)',
  note: 'Renders the shared NetflixTriage over /api/v1/imports/netflix/. The web-only extras are re-running auto-matching and the recorded-and-dismissed history list, which the server renders.',
};

export default function NetflixReviewScreen({ onBack, navigate }) {
  const [transport] = useState(() => {
    const auth = getActiveAuthSession();
    return auth?.request ? createNetflixActions(auth.request) : null;
  });
  const colors = integrationPalette(palette);
  return <Screen title="Netflix review" onBack={onBack}>
    {transport ? <NetflixTriage transport={transport} palette={{ ...colors, link: colors.link || colors.accent }} /> : <>
      <Text style={{ color: colors.textMuted }}>Sign in to your Floppy server to review your Netflix rows.</Text>
      <Button label="Sign In" palette={integrationButtonPalette(palette)} onPress={() => navigate?.('Auth')} />
    </>}
  </Screen>;
}
