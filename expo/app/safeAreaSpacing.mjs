export function horizontalContentPadding(insets, minimum) {
  return {
    paddingLeft: Math.max(0, minimum - insets.left),
    paddingRight: Math.max(0, minimum - insets.right),
  };
}

// An iPhone Duo held open and upright has a top row used only on its right, by the clock and the signal.
// The app's own top bar (menu button, then search) shares that row, in place of the system navigation bar,
// which would swallow its taps. Every other pose keeps the system bar.
export function usesTopRow(pose, insets) {
  return Boolean(pose.hasHinge && pose.key === 'open-vertical' && !insets.left && !insets.right && insets.top);
}

// The system does not report how wide the clock and signal are, so this is measured on the Duo.
const STATUS_CORNER = 132;
const MIN_TOP_BAR = 340;

export function topRowPadding(insets, width) {
  // Beside an open menu there may not be room next to the clock, so the bar sits below the row.
  const beside = width - STATUS_CORNER - 16 >= MIN_TOP_BAR;
  return { paddingTop: beside ? 16 : insets.top, paddingLeft: 16,
    paddingRight: beside ? STATUS_CORNER : 16, paddingBottom: 16 };
}
