import React, { useEffect, useState } from 'react';
import { useRouter, useLocalSearchParams } from 'expo-router';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { Screen } from '../components/Screen';
import { PreviewFrame } from '../components/PreviewFrame';
import { palette } from '../theme';
import { MarkdownPreview } from '../../../frontend/ui/MarkdownPreview';
import { InteractionGallery, galleryFamilies } from '../../../frontend/ui/InteractionGallery';

// Development only: every shared control on a device, with no account and no writes.
export default function InteractionPreview() {
  const { example = process.env.EXPO_PUBLIC_INTERACTION_PREVIEW } = useLocalSearchParams();
  const router = useRouter();
  const [family, setFamily] = useState('action');
  useEffect(() => {
    if (galleryFamilies.includes(example)) setFamily(example);
  }, [example]);
  useEffect(() => {
    if (!__DEV__) router.replace('/');
  }, [router]);
  if (!__DEV__) return null;
  return <PreviewFrame active="settings">
    <Screen title="Components" subtitle="Live examples. Nothing here is saved.">
      <InteractionGallery family={family} onFamily={setFamily} palette={palette} Preview={MarkdownPreview} renderSheet={renderBrowseSheet} />
    </Screen>
  </PreviewFrame>;
}
