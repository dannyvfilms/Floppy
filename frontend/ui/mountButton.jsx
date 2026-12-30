import React from 'react';
import { mountRoot } from '../settings/root';
import { actionIcons } from './actionIcons';
import { Icon } from './Icon';
import { Button } from './Button.web';

// The server wrote the same <button>; React replaces it, so htmx has to be told about the new node.
// `icon` names an action icon: the button then shows the icon alone and `label` is only its accessible name.
// `modal` is a popup-host spec that a press opens.
// `alpine` names a flag on the surrounding Alpine scope that a press sets (an episode row's `trackOpen` or
// `collectionOpen`), so the template carries no `@click` of its own.
export function mountButton(host, { label: text, type, attrs, icon, iconKey, alpine, modal, ...rest }) {
  const glyph = iconKey && actionIcons[iconKey];
  const label = glyph ? <Icon spec={glyph} size={16} color="currentColor" /> : icon ? undefined : text;
  const props = {
    ...rest,
    ...(icon ? { icon: actionIcons[icon] } : {}),
    ...(alpine ? { onClick: () => { const scope = window.Alpine?.$data(host); if (scope) scope[alpine] = true; } } : {}),
  };
  if (modal) props.onClick = () => window.dispatchEvent(new CustomEvent('floppy-open-modal', { detail: modal }));
  const unmount = mountRoot(host, <Button presentation={iconKey || 'form'} type={type} {...attrs} {...props}>{label}</Button>);
  if (Object.keys(attrs).some(name => name.startsWith('hx-'))) window.htmx?.process(host);
  return unmount;
}
