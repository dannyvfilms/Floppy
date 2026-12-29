import { Platform } from 'react-native';

// Native button sizes and touch targets (C-ACTION.2). See buttonSize.js.
const android = Platform.OS === 'android';

export const TOUCH_TARGET = android ? 48 : 44;

const sizes = {
  sm: { height: 36, label: 13 },
  md: { height: 44, label: 14 },
  lg: { height: 50, label: android ? 14 : 17, lineHeight: 24 },
};
sizes.base = sizes.md;

export function buttonSize(size) {
  return sizes[size] || sizes.sm;
}
