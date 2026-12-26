import React from 'react';
import { themePalette } from '../themePalette';

const defaultPalette = themePalette(['background:surfaceStrong', 'text', 'border']);

/** Browser slot. Keeps a real hidden file input so form submission, browser
 * selection and file-change tests keep working; the wrapping label supplies the
 * visible button and its accessible name.
 */
export function FilePicker({
  label,
  onChange,
  accept,
  multiple = false,
  disabled = false,
  palette = {},
  name,
  id,
  testID,
  required = false,
}) {
  const colors = { ...defaultPalette, ...palette };
  const themed = Object.keys(palette).length > 0;
  return <label
    className="ui-button ui-file-picker"
    role="button"
    aria-label={label}
    aria-disabled={disabled || undefined}
    tabIndex={disabled ? -1 : 0}
    onKeyDown={event => {
      if (disabled || (event.key !== 'Enter' && event.key !== ' ')) return;
      event.preventDefault();
      event.currentTarget.querySelector('input[type="file"]')?.click();
    }}
    data-testid={testID}
    style={themed ? {
      backgroundColor: colors.background,
      color: colors.text,
      borderColor: colors.border,
      opacity: disabled ? 0.5 : 1,
    } : undefined}>
    <input
      id={id}
      name={name}
      className="ui-sr-only"
      type="file"
      accept={accept}
      multiple={multiple}
      disabled={disabled}
      required={required}
      aria-hidden="true"
      tabIndex={-1}
      onChange={event => onChange?.(event)}
    />
    <span>{label}</span>
  </label>;
}
