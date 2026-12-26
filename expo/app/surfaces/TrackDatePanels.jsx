import React from 'react';
import { TrackTimeSteppers } from '../../../frontend/ui/trackDatePanels';

// Android and web have no native wheels for the Tracking date rows, so the time panel is the shared
// DateTimePicker's editable wheels (frontend/ui/trackDatePanels.jsx). iOS supplies the system controls in
// TrackDatePanels.ios.jsx. This file keeps the .jsx extension so Metro does not resolve it ahead of
// the .ios.jsx variant.
export const renderTimeWheels = args => <TrackTimeSteppers {...args} />;
// No month and year wheels here: the calendar's arrows step by month.
export const renderMonthYearWheels = undefined;
// The rating scale rows fall back to the shared stepper where there is no native wheel.
export const renderNumberWheel = undefined;
