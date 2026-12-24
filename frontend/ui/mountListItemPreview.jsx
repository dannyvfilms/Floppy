import React, { useState } from 'react';
import { mountRoot } from '../settings/root';
import { ListItemPreview } from './ListSearchView';
import { GroupedTextRow, RowGroup } from './GroupedRows';
import { webTokens } from './webTokens.web';

// The web's preview of a title picked in a list's search. The server sends the form that adds it; this window
// shows the title and submits that form.
function Preview({ host, props }) {
  const [open, setOpen] = useState(true);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState('');
  const [note, setNote] = useState('');
  if (!open) return null;
  const recommend = props.mode === 'recommend';
  function confirm() {
    const form = host.parentElement.querySelector('form');
    if (recommend) {
      form.elements.recommender_name.value = name;
      form.elements.note.value = note;
    }
    setBusy(true);
    form.requestSubmit();
  }
  return <ListItemPreview {...props} busy={busy} palette={webTokens} variant="web" onConfirm={confirm} onClose={() => setOpen(false)}>
    {recommend ? <RowGroup variant="web" palette={webTokens}>
      {props.askName ? <GroupedTextRow label={props.labels.name} help={props.labels.anonymous} value={name}
        onChangeText={setName} palette={webTokens} /> : null}
      <GroupedTextRow label={props.labels.note} placeholder={props.labels.notePlaceholder} value={note}
        onChangeText={setNote} multiline palette={webTokens} />
    </RowGroup> : null}
  </ListItemPreview>;
}

export function mountListItemPreview(host, props) {
  return mountRoot(host, <Preview host={host} props={props} />);
}
