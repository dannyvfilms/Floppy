import React, { useRef } from 'react';
import { Button } from '../Button';

/** Browser slot: the shared button in front of a real hidden file input, so form submission, browser
 * selection and file-change tests keep working.
 */
export function FilePicker({
  label,
  onChange,
  accept,
  multiple = false,
  disabled = false,
  tone = 'surface',
  size,
  width,
  name,
  id,
  testID,
  required = false,
}) {
  const root = useRef(null);
  return <div ref={root} className="ui-file-picker" data-testid={testID} style={width === 'full' ? { alignSelf: 'stretch' } : undefined}>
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
    <Button label={label} tone={tone} size={size} width={width} disabled={disabled} onPress={() => root.current?.querySelector('input').click()} />
  </div>;
}
