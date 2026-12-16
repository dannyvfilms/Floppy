import React from 'react';
import { mountRoot } from '../settings/root';
import { actionIcons } from './actionIcons';
import { Icon } from './Icon';
import { Button } from './Button.web';

// The server wrote the same <button>; React replaces it, so htmx has to be told about the new node.
export function mountButton(host, { label, type, attrs, iconKey, ...props }) {
  const icon = iconKey && actionIcons[iconKey];
  const content = icon ? <Icon spec={icon} size={16} color="currentColor" /> : label;
  const unmount = mountRoot(host,
    <Button type={type} {...attrs} {...props} presentation={iconKey || 'form'}>{content}</Button>);
  if (Object.keys(attrs).some(name => name.startsWith('hx-'))) window.htmx?.process(host);
  return unmount;
}
