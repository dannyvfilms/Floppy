// Button sizes and touch targets (C-ACTION.2), the only place they are set for shared controls.
// A button that names no size is 36 high on every platform. Browsers draw these through `.ui-button`
// in controls.css; scripts/buttonSize.test.mjs keeps the two in step.
export const TOUCH_TARGET = 44;

const sizes = {
  sm: { height: 32, label: 13, lineHeight: 20 },
  md: { height: 36, label: 14, lineHeight: 20 },
  lg: { height: 44, label: 16, lineHeight: 24 },
};

export function buttonSize(size) {
  return sizes[size] || sizes.md;
}
