import React, { useMemo, useState } from 'react';
import {
  BottomSheet, Button, Host, HStack, Image, List, Menu, NavigationStack, Picker, Text, Toggle, useNativeState,
} from '@expo/ui/swift-ui';
import {
  searchable,
  buttonStyle, font, foregroundStyle, frame, lineLimit, menuActionDismissBehavior, minimumScaleFactor, pickerStyle, tag,
} from '@expo/ui/swift-ui/modifiers';
import { filterDropdownOptions } from '../../../frontend/ui/dropdownMetrics';

// The iOS select for grouped rows (Calendar Links, Add Copy): a system Menu so the closed row can say "Upcoming" while the Liquid Glass menu
// lists the full names with the current one checked. A Picker alone can only show
// the selected item's own label.
export function renderSelectRowPicker({ label = 'Calendar Type', value, options, onChange, palette, customOptions, customLabel, searchPlaceholder }) {
  // A system Menu cannot host a search field, so a field with a Custom list keeps the
  // Liquid Glass menu for its own choices and opens the full list in a native searchable sheet.
  if (customOptions?.length) {
    return <CustomSearchPicker label={label} value={value} options={options} onChange={onChange} palette={palette}
      customOptions={customOptions} customLabel={customLabel} searchPlaceholder={searchPlaceholder} />;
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

function CustomSearchPicker({ label, value, options, onChange, palette, customOptions, customLabel = 'Custom', searchPlaceholder = 'Search' }) {
  const [sheet, setSheet] = useState(false);
  const [query, setQuery] = useState('');
  const text = useNativeState('');
  const choices = useMemo(() => filterDropdownOptions(customOptions, query), [customOptions, query]);
  const selected = options.find(option => option.value === value) || customOptions.find(option => option.value === value);
  const shown = selected?.displayLabel ?? (selected?.value ? selected.label : 'Select');
  const close = () => { setSheet(false); setQuery(''); text.value = ''; };
  return <Host matchContents>
    <Menu modifiers={[buttonStyle('plain')]}
      label={<HStack spacing={6}>
        <Text modifiers={[font({ size: 17 }), foregroundStyle(palette.textSecondary)]}>{shown}</Text>
        <Image systemName="chevron.up.chevron.down" size={13} color={palette.textSecondary} />
      </HStack>}>
      <Picker label={label} selection={value} onSelectionChange={onChange} modifiers={[pickerStyle('inline')]}>
        {options.map(option => <Text key={option.value} modifiers={[tag(option.value)]}>{option.label}</Text>)}
      </Picker>
      <Button label={customLabel} systemImage="chevron.right" onPress={() => setSheet(true)} />
    </Menu>
    <BottomSheet isPresented={sheet} onIsPresentedChange={open => (open ? setSheet(true) : close())}>
      <NavigationStack>
        <List modifiers={[searchable(text, { prompt: searchPlaceholder, placement: 'navigationBarDrawer', onChange: setQuery })]}>
          {choices.map(option => <Button key={option.value} label={option.label}
            systemImage={option.value === value ? 'checkmark' : undefined}
            modifiers={[buttonStyle('plain'), foregroundStyle(palette.text)]}
            onPress={() => { onChange(option.value); close(); }} />)}
        </List>
      </NavigationStack>
    </BottomSheet>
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
