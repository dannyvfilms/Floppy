import React, { useMemo, useState } from 'react';
import {
  BottomSheet, Button, ContentUnavailableView, Host, HStack, Image, List, Menu, NavigationStack, Picker, Text, Toggle, Toolbar, ToolbarItem, useNativeState,
} from '@expo/ui/swift-ui';
import {
  labelsHidden, navigationTitle, searchable,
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

// The expanded catalog is a native searchable list in a sheet (the selection family's "searchable selection"
// pattern; docs/architecture/ui-modernization.md, "Menu and selection layout contract"). Selection is a native
// inline Picker, so the system owns the checkmark gutter: every row keeps its label in place whether or not it is
// chosen. A Close button leads the toolbar; swiping the sheet down also dismisses it. Choosing, closing or
// swiping never touches the parent editor's draft: only a choice calls `onChange`, and only for this field.
function CustomSearchPicker({ label, value, options, onChange, palette, customOptions, customLabel = 'More…',
  searchPlaceholder = 'Search', emptyLabel = 'No results' }) {
  const [sheet, setSheet] = useState(false);
  const [query, setQuery] = useState('');
  const text = useNativeState('');
  const choices = useMemo(() => filterDropdownOptions(customOptions, query), [customOptions, query]);
  const selected = options.find(option => option.value === value) || customOptions.find(option => option.value === value);
  const shown = selected?.displayLabel ?? (selected?.value ? selected.label : 'Select');
  // A value chosen from the expanded list shows, checked, at the top of the menu that opened it.
  const expanded = value && !options.some(option => option.value === value) ? customOptions.find(option => option.value === value) : null;
  const close = () => { setSheet(false); setQuery(''); text.value = ''; };
  return <Host matchContents>
    <Menu modifiers={[buttonStyle('plain')]}
      label={<HStack spacing={6}>
        <Text modifiers={[font({ size: 17 }), foregroundStyle(palette.textSecondary)]}>{shown}</Text>
        <Image systemName="chevron.up.chevron.down" size={13} color={palette.textSecondary} />
      </HStack>}>
      <Picker label={label} selection={value} onSelectionChange={onChange} modifiers={[pickerStyle('inline')]}>
        {[...(expanded ? [expanded] : []), ...options].map(option => <Text key={option.value} modifiers={[tag(option.value)]}>{option.label}</Text>)}
      </Picker>
      {/* No icon: iOS 27 draws a menu item's symbol before its label, which would break the label column, and
          the ellipsis in the label already says more is coming. Web keeps a trailing chevron. */}
      <Button label={customLabel} onPress={() => setSheet(true)} />
    </Menu>
    <BottomSheet isPresented={sheet} onIsPresentedChange={open => (open ? setSheet(true) : close())}>
      <NavigationStack>
        <Toolbar>
          {/* 'automatic', not 'navigationBarDrawer': the drawer stays hidden on iPhone Duo until the list is pulled
              down, so the sheet opened with no visible search there. */}
          <List modifiers={[navigationTitle(label), searchable(text, { prompt: searchPlaceholder, placement: 'automatic', onChange: setQuery })]}>
            {choices.length
              // The sheet title already names the field, so the picker's own section header is hidden.
              ? <Picker label={label} selection={value} modifiers={[pickerStyle('inline'), labelsHidden()]}
                onSelectionChange={next => { onChange(next); close(); }}>
                {choices.map(option => <Text key={option.value} modifiers={[tag(option.value)]}>{option.label}</Text>)}
              </Picker>
              : <ContentUnavailableView title={emptyLabel} systemImage="magnifyingglass" />}
          </List>
          <Toolbar.Content>
            <ToolbarItem placement="cancellationAction"><Button label="Close" systemImage="xmark" onPress={close} /></ToolbarItem>
          </Toolbar.Content>
        </Toolbar>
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
