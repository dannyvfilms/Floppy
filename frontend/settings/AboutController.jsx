import React, { useEffect, useRef, useState } from 'react';
import { View } from 'react-native';
import { aboutFromPayload } from './settingsTransportCore.js';
import { SettingsAboutView } from '../pages/SettingsAboutView';
import { Button } from '../ui/Button';
import { CopyBlock } from '../ui/CopyBlock';
import { GroupNote } from '../ui/GroupedRows';
import { RatingSheet } from '../ui/RatingSheet';

// The About page on every platform. The host loads `data` and supplies links,
// files, the clipboard, install state and the palette.
export function AboutController({ transport, data, palette, link, copyText, saveFile, install,
  cache, banner, onOpenUtilities, copyLabel = 'Copy', copiedLabel = 'Copied', heading = true }) {
  const about = { ...aboutFromPayload(data, transport.serverUrl), sponsorUrl: data.sponsorUrl };
  const presentation = data.presentation || {};
  const labels = Object.fromEntries(Object.entries(presentation).map(([key, value]) => [key, value.labels || {}]));
  const icons = presentation.resources?.icons || {};
  const [releases, setReleases] = useState(about.releases);
  const [releasesLoading, setReleasesLoading] = useState(!about.releasesLoaded && !about.releases.length);
  const [preview, setPreview] = useState(null);
  const sequence = useRef(0);

  useEffect(() => {
    if (about.releasesLoaded || about.releases.length) return undefined;
    let active = true;
    transport.loadWhatsNew()
      .then(result => { if (active) setReleases(result?.releases || []); })
      .catch(() => {})
      .finally(() => { if (active) setReleasesLoading(false); });
    return () => { active = false; };
  }, [transport, about.releasesLoaded, about.releases.length]);

  async function show(spec) {
    const request = ++sequence.current;
    setPreview({ spec, loading: true });
    try {
      const text = await transport.loadSpecification(spec.path);
      if (request === sequence.current) setPreview({ spec, text });
    } catch {
      if (request === sequence.current) setPreview({ spec, error: 'Could not load this specification.' });
    }
  }

  async function download(spec) {
    try {
      await saveFile(spec, () => transport.loadSpecification(spec.path));
    } catch {
      setPreview({ spec, error: 'Could not download this specification.' });
    }
  }

  const close = () => { sequence.current += 1; setPreview(null); };
  const colors = palette || {};

  return <>
    <SettingsAboutView about={{ ...about, releases }} labels={labels} icons={icons} link={link}
      releasesLoading={releasesLoading} install={install} onPreview={show} onDownload={download}
      cache={cache} banner={banner} onOpenUtilities={onOpenUtilities} heading={heading} palette={palette} />
    {preview ? <RatingSheet open title={preview.spec.label} closeLabel="Close" onClose={close} palette={colors}
      footer={<View style={{ flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 8, padding: 12 }}>
        {preview.error ? <Button label="Retry" width="auto" onPress={() => show(preview.spec)} />
          : <Button label="Download" width="auto" disabled={preview.loading} onPress={() => download(preview.spec)} />}
      </View>}>
      {preview.loading ? <GroupNote palette={colors}>Loading…</GroupNote>
        : preview.error ? <GroupNote tone="danger" palette={colors}>{preview.error}</GroupNote>
          : <CopyBlock text={preview.text} palette={colors} copyLabel={copyLabel} copiedLabel={copiedLabel}
            onCopy={copyText} />}
    </RatingSheet> : null}
  </>;
}
