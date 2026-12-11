import React from 'react';
import { Host, HStack, Image, Menu, Picker, Text, Toggle } from '@expo/ui/swift-ui';
import {
  buttonStyle, font, foregroundStyle, frame, lineLimit, menuActionDismissBehavior, minimumScaleFactor, pickerStyle, tag,
} from '@expo/ui/swift-ui/modifiers';
import { SelectField } from '../../../frontend/ui/SelectField';

// The iOS select for grouped rows (Calendar Links, Add Copy): a system Menu so the closed row can say "Upcoming" while the Liquid Glass menu
// lists the full names with the current one checked. A Picker alone can only show
// the selected item's own label.
export function renderSelectRowPicker({ label = 'Calendar Type', value, options, onChange, palette, customOptions, customLabel, searchPlaceholder }) {
  // A searchable Custom submenu cannot live in the system menu, so fields
  // that carry one (a game's Platform) use the shared dropdown instead.
  if (customOptions?.length) {
    return <SelectField label={label} labelHidden value={value} options={options}
      customOptions={customOptions} customLabel={customLabel} searchPlaceholder={searchPlaceholder}
      palette={palette} popover
      onChange={event => onChange(event.target.value)}
      triggerStyle={{ borderWidth: 0, backgroundColor: 'transparent', paddingHorizontal: 0, paddingVertical: 0 }}
      triggerTextStyle={{ color: palette.textSecondary, fontSize: 16 }} />;
  }
  const selected = options.find(option => option.value === value);
  const shown = selected?.displayLabel ?? (selected?.value ? selected.label : 'Select');
  return <Host matchContents>
    <Menu modifiers={[buttonStyle('plain')]}
      label={<HStack spacing={6}>
        <Text modifiers={[font({ size: 17 }), foregroundStyle(palette.textSecondary)]}>{shown}</Text>
        <Image systemName="chevron.up.chevron.down" size={13} color={palette.textSecondary} />
      </HStack>}>
      <Picker label={label} selection={value} onSelectionChange={onChange}
        modifiers={[pickerStyle('inline')]}>
        {options.map(option => <Text key={option.value} modifiers={[tag(option.value)]}>{option.label}</Text>)}
      </Picker>
    </Menu>
  </Host>;
}

// A SwiftUI Picker owns one value. A menu of toggles keeps the Liquid Glass
// styling and stays open while the viewer checks or unchecks several choices.
export function renderMultiSelectRowPicker({ summary, options, groups, selected, onToggle, palette }) {
  const choices = items => items.map(({ value, label }) => <Toggle key={value} label={label}
    isOn={selected.has(value)} onIsOnChange={() => onToggle(value, label)}
    modifiers={[menuActionDismissBehavior('disabled')]} />);
  return <Host matchContents>
    <Menu modifiers={[buttonStyle('plain')]}
      label={<HStack spacing={6} modifiers={[frame({ width: 124, alignment: 'trailing' })]}>
        {/* A changing selection summary must not move the iOS menu anchor. */}
        <Text modifiers={[font({ size: 17 }), lineLimit(1), minimumScaleFactor(0.8),
          foregroundStyle(palette.textSecondary)]}>{summary}</Text>
        <Image systemName="chevron.up.chevron.down" size={13} color={palette.textSecondary} />
      </HStack>}>
      {groups?.length ? groups.map(group => <Menu key={group.key} label={group.label}>
        {/* A meaningful default keeps the native checkmark gutter present at zero selections. */}
        <Toggle label={group.reset.label} isOn={!group.options.some(option => selected.has(option.value))}
          onIsOnChange={group.reset.onPress} modifiers={[menuActionDismissBehavior('disabled')]} />
        {choices(group.options)}
      </Menu>) : choices(options || [])}
    </Menu>
  </Host>;
}
