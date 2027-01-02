import React, { useState } from 'react';
import { mountRoot } from './root';
import { SelectField } from '../ui/SelectField';
import { discoverLanguageCopy as copy, orderLanguageOptions } from '../ui/discoverLanguages.mjs';
import { themePalette } from '../ui/themePalette';

const palette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'accent:link',
], { radius: 8 });

// One field inside a server-rendered card. The card draws the label and help.
function DiscoverLanguageField({ field, value: saved, options, onChange }) {
  const multiple = field === 'languages';
  const [value, setValue] = useState(saved);
  return <SelectField id={`discover-${field}`} label={copy[field].label} labelHidden popover menuAlign="start" iconChevron
    multiple={multiple} searchable={multiple} value={value} palette={palette}
    options={multiple ? orderLanguageOptions(options, globalThis.navigator?.languages) : options}
    placeholder={copy.languages.placeholder} searchPlaceholder={copy.languages.search} emptyLabel={copy.languages.empty}
    onChange={event => { setValue(event.target.value); onChange(event.target.value); }} />;
}

// Browser adapter: the Preferences form is still server-rendered, so each choice
// is written to the input beside its React root.
export function mountDiscoverLanguages(host, props) {
  const input = host.parentElement.querySelector('input[type="hidden"]');
  const write = value => {
    input.value = [value].flat().join(',');
    // The form's unsaved-changes tracker listens for this.
    input.dispatchEvent(new Event('change', { bubbles: true }));
  };
  return mountRoot(host, <DiscoverLanguageField {...props} onChange={write} />);
}
