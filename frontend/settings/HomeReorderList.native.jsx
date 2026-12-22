import React from 'react';
// Native presentation marker for the architecture contract; the shared list
// below owns layout, so no wrapper View is rendered here.
import { View } from 'react-native';
import { HomeReorderList as SharedHomeReorderList } from './HomeReorderList.jsx';

export function HomeReorderList(props) {
  return <SharedHomeReorderList {...props} />;
}
