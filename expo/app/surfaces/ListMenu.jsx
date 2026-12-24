import React from 'react';
import { ListMenuButton } from '../../../frontend/ui/ListHeader';

// Android and Expo web open the shared dropdown under the button; only iOS draws a system menu (ListMenu.ios.jsx).
export function renderListMenu(props) {
  return <ListMenuButton {...props} />;
}

// The layout switch uses the shared dropdown here for the same reason.
export const renderViewMenu = undefined;
