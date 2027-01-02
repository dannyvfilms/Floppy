import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parse } from '@babel/parser';
import { fingerprint } from './ui_patterns.mjs';
import { toolbarAdvisories, toolbarFindings } from './ui_toolbar_checks.mjs';

const program = source => parse(source, { sourceType: 'module', plugins: ['jsx', 'typescript'] }).program;
const blocking = source => toolbarFindings(program(source), 'example.jsx', fingerprint).map(f => f.reason);
const warnings = source => toolbarAdvisories(program(source), 'example.jsx', fingerprint).map(f => f.reason);
const bar = content => `<View accessibilityRole="toolbar" variant="view">${content}</View>`;
const bulk = content => `<View accessibilityRole="toolbar" variant="selection">${content}</View>`;
const button = label => `<Button label="${label}"/>`;

test('count independent view controls and preserve combined triggers', () => {
  assert.match(blocking(bar(['Filters', 'Status', 'Sort', 'Refresh'].map(button).join('')))[0], /more than three/);
  assert.match(blocking(bar('<View>' + ['Filters', 'Status', 'Sort', 'Direction'].map(button).join('') + '</View>'))[0], /more than three/);
  assert.match(blocking(bar('<Button label="A"/><Button label="B"/><Button label="C"/><IconButton label="D"/>'))[0], /more than three/);
  assert.deepEqual(blocking(bar(['Filters', 'Status', 'Sort and direction'].map(button).join(''))), []);
  assert.deepEqual(blocking(bar('<ToolbarMenu label="Sort"><DropdownItem label="Ascending"/><DropdownItem label="Descending"/></ToolbarMenu><Button label="Filters"/><Button label="Status"/>')), []);
  assert.deepEqual(blocking('<Heading><Button label="Refresh"/></Heading>' + ''), []);
  assert.deepEqual(blocking(bar('<Button label="A"/><Button label="B"/><Button label="C"/><Button label="D" disabled/>')), []);
});

test('clear belongs last in the Filters menu and outside the view bar', () => {
  assert.match(blocking(bar(button('Filters') + button('Clear all filters')))[0], /Clear belongs/);
  assert.match(blocking('<FiltersMenu><DropdownItem label="Clear all filters"/><DropdownItem label="Status"/></FiltersMenu>')[0], /final actionable/);
  assert.match(blocking('<DropdownMenu label="Filters"><MenuItem label="Clear all filters"/><MenuItem label="Status"/></DropdownMenu>')[0], /final actionable/);
  assert.deepEqual(blocking('<FiltersMenu><DropdownItem label="Status"/><DropdownItem label="Clear all filters"/><Divider/></FiltersMenu>'), []);
  assert.deepEqual(blocking('<FiltersMenu><DropdownItem label="Clear all filters"/><DropdownItem label="Unavailable" disabled/></FiltersMenu>'), []);
  assert.deepEqual(blocking('<NoResults><Button label="Clear filters"/></NoResults>'), []);
});

test('selection commands exclude close and overflow, and require a selection', () => {
  assert.match(blocking(bulk(['Delete', 'Move', 'Tag', 'Rate'].map(button).join('')))[0], /more than three direct/);
  assert.match(blocking('{selectedCount === 0 && ' + bulk(button('Delete')) + '}')[0], /zero selected/);
  assert.match(blocking('{count == 0 && ' + bulk(button('Move')) + '}')[0], /zero selected/);
  assert.deepEqual(blocking(bulk(['Close', 'Delete', 'Move', 'Tag', 'More actions'].map(button).join(''))), []);
  assert.deepEqual(blocking('{count === 0 && <NoResults><Button label="Clear filters"/></NoResults>}'), []);
  assert.deepEqual(blocking('{count > 0 && ' + bulk(button('Delete')) + '}'), []);
});

test('uncertain counts and explicit height differences remain advisory', () => {
  const conditional = bar(['A', 'B', 'C'].map(button).join('') + '{extra && <Button label="D"/>}');
  assert.deepEqual(blocking(conditional), []);
  assert.match(warnings(conditional)[0], /Conditional controls/);
  const heights = bar('<Button label="A" style={{height:40}}/><Button label="B" style={{height:44}}/>');
  assert.deepEqual(blocking(heights), []);
  assert.match(warnings(heights)[0], /Unequal explicit/);
  assert.deepEqual(warnings(bar('<Button label="A" style={{height:40}}/><Button label="B" style={{height:40}}/>')), []);
});

test('import aliases and nested owners retain separate counts', () => {
  assert.match(blocking('import {Button as B} from "ui"; ' + bar('<B label="A"/><B label="B"/><B label="C"/><B label="D"/>'))[0], /more than three/);
  assert.deepEqual(blocking(bar(button('A') + bulk(['Close', 'Delete', 'Move', 'Tag'].map(button).join('')))), []);
  assert.deepEqual(blocking(bar('<Button label="A"><Icon/><Text>A</Text></Button><Button label="B"/><Button label="C"/>')), []);
});

test('statistics menus and commands share the toolbar owner', () => {
  const stats = content => `<View testID="stats-toolbar">${content}</View>`;
  const choices = '<View><Menu id="range"/></View><View><Menu id="media"/></View>';
  const refresh = '<Pressable accessibilityRole="button" onPress={refresh}/>';
  assert.match(blocking(stats(choices + '<View><Menu id="export"/></View>' + refresh))[0], /more than three/);
  assert.deepEqual(blocking(stats(choices + refresh)), []);
  assert.deepEqual(blocking('<>' + stats(choices + refresh) + '<Heading><Button label="Export"/></Heading></>'), []);
  assert.match(warnings(stats(choices + '{exporter && <Menu id="export"/>}' + refresh))[0], /Conditional controls/);
});

test('unknown toolbar ownership needs review', () => {
  const unknown = '<View accessibilityRole="toolbar">' + ['A', 'B', 'C', 'D'].map(button).join('') + '</View>';
  assert.deepEqual(blocking(unknown), []);
  assert.match(warnings(unknown)[0], /ownership needs review/);
  assert.match(blocking('<BulkActionBar count={0} actions={[{label:"Delete"}]}/>')[0], /zero selected/);
  assert.match(blocking('<BulkActionBar count={3} actions={[{label:"A"},{label:"B"},{label:"C"},{label:"D"}]}/>')[0], /more than three/);
  assert.deepEqual(blocking('<BulkActionBar count={3} actions={[{label:"A"},{label:"B"},{label:"C"},{label:"More",items:[]}]}/>'), []);
});
