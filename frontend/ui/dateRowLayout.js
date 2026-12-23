// A date row keeps its date and time on the label's line at every width. On a narrow sheet it steps
// down to smaller pills, then to a numeric date, instead of wrapping or cutting the date off.
// Widths are estimated from character counts, on the generous side: there is no text measurement
// that web and native share.

const TIERS = [
  { fontSize: 17, meridiemSize: 14, padding: 12, gap: 8, numeric: false },
  { fontSize: 15, meridiemSize: 12, padding: 8, gap: 6, numeric: false },
  { fontSize: 15, meridiemSize: 12, padding: 8, gap: 6, numeric: true },
  { fontSize: 13, meridiemSize: 11, padding: 6, gap: 4, numeric: true },
];

const CHAR_EM = 0.52;
const LABEL_CHAR = 8.4;
const LABEL_GAP = 8;
const CLEAR_SIZE = 30;
const ICON_SIZE = 28;

export function numericDateText(parts) {
  return `${parts.month + 1}/${parts.day}/${String(parts.year % 100).padStart(2, '0')}`;
}

function pillsWidth(tier, { dateText, numericText, time }) {
  const date = (tier.numeric ? numericText : dateText).length * CHAR_EM * tier.fontSize + tier.padding * 2;
  if (!time) return date;
  const clock = time.clock.length * CHAR_EM * tier.fontSize;
  const meridiem = (time.meridiem.length + 1) * CHAR_EM * tier.meridiemSize;
  return date + tier.gap + clock + meridiem + tier.padding * 2;
}

// `width` is the row's own, inside the group's padding; 0 before it has been laid out.
export function dateRowLayout({ width, label, icon, clearable, ...text }) {
  if (!width) return { ...TIERS[0], clearInPanel: false };
  const room = width - label.length * LABEL_CHAR - LABEL_GAP - (icon ? ICON_SIZE : 0);
  const clear = tier => (clearable ? CLEAR_SIZE + tier.gap : 0);
  const fits = TIERS.find(tier => pillsWidth(tier, text) + clear(tier) <= room);
  if (fits) return { ...fits, clearInPanel: false };
  // Nothing holds the clear button too, so it moves under the row with the open picker.
  const bare = TIERS.find(tier => pillsWidth(tier, text) <= room) || TIERS[TIERS.length - 1];
  return { ...bare, clearInPanel: clearable };
}
