import React, { useEffect, useState } from 'react';
import { nextComponentPreview } from '../data/componentPreviewControl';
import { Image, Platform } from 'react-native';
import providerLogo from '../../../src/static/img/netflix-logo.png';
import { useRouter, useLocalSearchParams } from 'expo-router';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { Screen, Section } from '../components/Screen';
import { SectionHeading } from '../components/MusicParts';
import { PreviewFrame } from '../components/PreviewFrame';
import { palette } from '../theme';
import { MarkdownPreview } from '../../../frontend/ui/MarkdownPreview';
import { Button } from '../../../frontend/ui/Button';
import { InteractionGallery, galleryFamilies } from '../../../frontend/ui/InteractionGallery';

const providerLogoSource = typeof providerLogo === 'string' ? providerLogo : Image.resolveAssetSource(providerLogo)?.uri;

function NativeSectionExamples() {
  const [retry, setRetry] = useState(false);
  return <>
    <Section title={retry ? 'People' : 'People could not load'}
      copy={retry ? 'No people match this filter.' : 'Check the connection and try again.'}>
      {!retry ? <Button label="Retry" width="auto" onPress={() => setRetry(true)} /> : null}
    </Section>
    <SectionHeading title="Albums" meta="3" copy="Recently played music" />
  </>;
}

// Development only: every shared control on a device, with no account and no writes.
export default function InteractionPreview() {
  const { example = process.env.EXPO_PUBLIC_INTERACTION_PREVIEW } = useLocalSearchParams();
  const mode = process.env.EXPO_PUBLIC_INTERACTION_PREVIEW;
  const capture = mode === 'catalog' || mode === 'catalog-gaps';
  const captureFamilies = galleryFamilies.filter(id => id.startsWith('gap-') === (mode === 'catalog-gaps'));
  const router = useRouter();
  const [family, setFamily] = useState(mode === 'catalog-gaps' ? captureFamilies[0] : 'action');
  useEffect(() => {
    if (galleryFamilies.includes(example)) setFamily(example);
  }, [example]);
  // The optional local capture driver selects fixtures and waits for the
  // committed family before taking a simulator screenshot.
  const controlPort = process.env.EXPO_PUBLIC_COMPONENT_PREVIEW_CONTROL;
  useEffect(() => {
    if (!__DEV__ || !capture || !/^\d{4,5}$/.test(controlPort || '')) return;
    let cancelled = false;
    let timer;
    async function poll() {
      try {
        const next = await nextComponentPreview(controlPort, Platform.OS, family);
        if (!cancelled && galleryFamilies.includes(next)) setFamily(next);
      } catch {
        // The driver is optional and the picker remains usable when it stops.
      }
      if (!cancelled) timer = setTimeout(poll, 300);
    }
    timer = setTimeout(poll, 300);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [capture, controlPort, family]);
  useEffect(() => {
    if (!__DEV__) router.replace('/');
  }, [router]);
  if (!__DEV__) return null;
  return <PreviewFrame active="settings">
    <Screen title="Components" subtitle="Live examples. Nothing here is saved.">
      {capture ? <Button label="Next example" width="auto"
        onPress={() => setFamily(captureFamilies[(captureFamilies.indexOf(family) + 1) % captureFamilies.length])} /> : null}
      <InteractionGallery family={family} onFamily={setFamily} palette={palette} Preview={MarkdownPreview}
        renderSheet={renderBrowseSheet} initialOpen={Boolean(capture && controlPort)} NativeSectionExamples={NativeSectionExamples}
        providerLogoSource={providerLogoSource} />
    </Screen>
  </PreviewFrame>;
}
