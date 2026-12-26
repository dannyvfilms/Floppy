import React from 'react';
import { View } from 'react-native';
import { valueFromDate } from './dateTime';
import { DateTimePicker } from './DateTimePicker';

// The Tracking date rows' time panel where there are no native wheels (web, Android): the shared
// DateTimePicker's editable wheels. iOS supplies system wheels in expo/app/surfaces/TrackDatePanels.ios.jsx.
export function TrackTimeSteppers({ date, onValue, trackTime, use12Hour, palette }) {
  return <View style={{ alignSelf: 'stretch', maxWidth: 420, width: '100%', marginHorizontal: 'auto' }}>
    <DateTimePicker inline timeOnly open value={valueFromDate(date, trackTime)} onChange={onValue}
      trackTime={trackTime} use12Hour={use12Hour} palette={palette?.dateTime || {}} />
  </View>;
}

export const renderTimeSteppers = args => <TrackTimeSteppers {...args} />;
