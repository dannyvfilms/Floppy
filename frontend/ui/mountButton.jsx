import React from 'react';
import { mountRoot } from '../settings/root';
import { Button } from './Button.web';
import { actionIcons } from './actionIcons';

// The server wrote the same <button>; React replaces it, so htmx has to be told about the new node.
// `icon` names an action icon: the button then shows the icon alone and `label` is only its accessible name.
// `alpine` names a flag on the surrounding Alpine scope that a press sets (an episode row's `trackOpen` or
// `collectionOpen`), so the template carries no `@click` of its own.
export function mountButton(host, { label: text, type, attrs, icon, alpine, ...rest }) {
  const label = icon ? undefined : text;
  const props = {
    ...rest,
    ...(icon ? { icon: actionIcons[icon] } : {}),
    ...(alpine ? { onClick: () => { const scope = window.Alpine?.$data(host); if (scope) scope[alpine] = true; } } : {}),
  };
  const unmount = mountRoot(host, <Button flat type={type} {...attrs} {...props}>{label}</Button>);
  if (Object.keys(attrs).some(name => name.startsWith('hx-'))) window.htmx?.process(host);
  return unmount;
}
