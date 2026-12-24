import React from 'react';
// Marks this as native presentation for the architecture contract; the shared ring owns the layout.
import { View } from 'react-native';
import { Spinner as SharedSpinner } from './Spinner.jsx';

// iOS and Android run the loop on the native driver, which repeats it; browsers use Spinner.web.jsx.
export function Spinner(props) {
  return <SharedSpinner {...props} />;
}
