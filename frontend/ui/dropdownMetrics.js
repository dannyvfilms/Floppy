import { matchesText } from './foldText.mjs';

// One size for the app's small option dropdowns (the sidebar row options and the
// Search media type menu), so they match on web and native. The sidebar row options
// set the size; change it here, not in each menu.
export const DROPDOWN = {
  width: 208,
  // About six rows: with this much room below its trigger a longer menu still opens down, and scrolls.
  minHeight: 240,
  radius: 8,
  paddingVertical: 4,
  itemPaddingHorizontal: 12,
  itemPaddingVertical: 10,
  itemGap: 8,
  fontSize: 14,
  // Fixed leading slots (see "Menu and selection layout contract" in docs/architecture/ui-modernization.md).
  // They are reserved for every peer row, so a row's label never moves when its state changes.
  selectionGutter: 18,
  iconSlot: 20,
  chevronSlot: 12,
};

// The layout slots a group of peer rows reserves, decided once from the group so no consumer measures
// its own spacing. A group of values to choose from (a select, a checked menu) reserves the selection
// gutter even when nothing is selected. A group where any row carries an identity logo reserves the icon
// slot for all of them; a row without one draws the shared fallback there. A command menu reserves
// neither unless a row has an icon. `selectable` is false for commands.
export function dropdownRowLayout(options = [], { selectable = true } = {}) {
  const rows = Array.isArray(options) ? options : [];
  return {
    selectionGutter: Boolean(selectable),
    iconSlot: rows.some(option => Boolean(option && option.icon)),
  };
}

export function toggleDropdownSelection(selected, value) {
  return selected.includes(value) ? selected.filter(entry => entry !== value) : [...selected, value];
}

// The searchable Custom submenu's rows: the query trimmed, matched
// ignoring capitals and accents against each label (an empty query shows all), sorted
// alphabetically by label. The input list is not mutated.
export function filterDropdownOptions(options, query) {
  const labelOf = option => String(option?.label ?? option?.value ?? '');
  return (options || [])
    .filter(option => matchesText(labelOf(option), query))
    .sort((a, b) => labelOf(a).localeCompare(labelOf(b)));
}

// Under the trigger. It opens above only when fewer than `minHeight` (about six rows, or the whole menu if
// shorter) fit below and there is more room above; a longer menu gets shorter and scrolls. `align: 'end'` (the default, for a trigger
// at the right such as a gear or a row's dots) lines the right edges up and, when that would push the menu
// past the left screen edge, lines the left edges up instead. `align: 'start'` (a toolbar trigger) lines the
// left edges up and only slides the menu left when it would run past the right edge. Either way it stays
// inside the screen.
export function dropdownPlacement(anchor, bounds, estimatedHeight = 112, width = DROPDOWN.width, align = 'end',
  inset = { top: 0, right: 0, bottom: 0, left: 0 }) {
  // A menu whose search field opens the keyboard asks for more room with `anchor.minHeight`.
  const minHeight = anchor.minHeight ?? DROPDOWN.minHeight;
  const x = anchor.x - bounds.x;
  const y = anchor.y - bounds.y;
  const triggerRight = x + anchor.width;
  // The usable area is the screen less the safe area (the side rail, say): the menu is placed inside it.
  const minLeft = inset.left + 8;
  const maxLeft = Math.max(minLeft, bounds.width - inset.right - width - 8);
  const fitLeft = (left) => Math.min(Math.max(minLeft, left), maxLeft);
  const horizontal = align === 'start'
    ? { left: fitLeft(x) }
    : triggerRight - width >= minLeft
      ? { right: Math.max(inset.right + 8, bounds.width - triggerRight) }
      : { left: fitLeft(x) };
  const usableBottom = bounds.height - inset.bottom;
  const below = y + anchor.height + 4;
  const roomBelow = usableBottom - 8 - below;
  const roomAbove = y - 4 - 8 - inset.top;
  return roomBelow < Math.min(estimatedHeight, minHeight) && roomAbove > roomBelow
    ? { ...horizontal, bottom: Math.max(8 + inset.bottom, bounds.height - y + 4) }
    : { ...horizontal, top: below };
}

// Rows matching a search, in the caller's order (unlike `filterDropdownOptions`,
// which sorts). An empty query keeps every row.
export function searchDropdownOptions(options, query) {
  return (options || []).filter(option => matchesText(String(option?.label ?? option?.value ?? ''), query));
}

// The chosen rows first, both groups keeping their order.
export function pinDropdownOptions(options, pinned) {
  const first = new Set(pinned || []);
  return [...(options || []).filter(option => first.has(option.value)),
    ...(options || []).filter(option => !first.has(option.value))];
}
