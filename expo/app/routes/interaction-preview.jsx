import React, { useEffect } from 'react';
import { useRouter, useLocalSearchParams } from 'expo-router';
import { Screen } from '../components/Screen';
import { PreviewFrame } from '../components/PreviewFrame';
import { palette } from '../theme';
import { MarkdownPreview } from '../../../frontend/ui/MarkdownPreview';
import { InteractionGallery } from '../../../frontend/ui/InteractionGallery';

export default function InteractionPreview() {
  const { example = process.env.EXPO_PUBLIC_INTERACTION_PREVIEW } = useLocalSearchParams();
  const router = useRouter();
  useEffect(() => {
    if (!__DEV__) router.replace('/');
  }, [router]);
  if (!__DEV__) return null;
  const initial = ['rating', 'feedback'].includes(example) ? example : 'group';
  return <PreviewFrame active="settings">
    <Screen title="Component gallery" subtitle="Local examples · no account changes">
      <InteractionGallery key={initial} initial={initial} palette={palette} Preview={MarkdownPreview} />
    </Screen>
  </PreviewFrame>;
}
