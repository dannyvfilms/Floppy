import { View } from 'react-native';
import { copyText } from '../../../frontend/ui/clipboard.native';
import { floppyActionKey } from '../../../frontend/ui/floppyIdentity';
import { FloppyIdentityControls } from '../../../frontend/ui/MetadataReview';
import { getActiveAuthSession } from '../data/authSession';
import { saveMetadataField, submitFloppyAction } from '../data/detailTransport';
import { resolveServerUrl } from '../data/detailTransportCore';

// Puts a record's Floppy ID and field sources at the foot of the Track sheet's Metadata tab.
// The web does the same from its server template (floppy_identity_controls.html).
export function withIdentityFooter(tabs, { palette, onChanged }) {
  return tabs.map(tab => {
    const floppy = tab.id === 'metadata' ? tab.floppy : null;
    if (!floppy) return tab;
    return { ...tab, footer: <View style={{ gap: 8, marginTop: 16 }}>
      <FloppyIdentityControls key={floppy.floppy_id} heading="Advanced" palette={palette} onCopy={copyText}
        model={{ ...floppy, canonical_url: resolveServerUrl(floppy.canonical_url, getActiveAuthSession()?.serverUrl) }}
        onSaveField={async (field, value) => {
          await saveMetadataField(floppy.metadata_field_url_template, field, value);
          await onChanged({ artwork: ['poster', 'backdrop', 'logo', 'episode_thumbnail'].includes(field) });
        }}
        onAction={async (command, payload) => {
          await submitFloppyAction(floppy.identity_actions[floppyActionKey(command, payload)], payload);
          await onChanged({ watched: command === 'watch' });
        }} />
    </View> };
  });
}
