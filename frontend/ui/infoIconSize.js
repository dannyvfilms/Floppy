/** The info icon's circle is as tall as the capitals of the text it follows (F-ICON.2). */
export function infoIconSize(textSize) {
  return Math.max(12, textSize - 4);
}
