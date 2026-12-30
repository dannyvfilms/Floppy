import test from 'node:test';
import assert from 'node:assert/strict';
import {parse} from '@babel/parser';
import {colorFindings} from './ui_color_checks.mjs';
import {fingerprint} from './ui_patterns.mjs';

const scan = source => colorFindings(parse(source, {sourceType:'module', plugins:['jsx','typescript']}).program,
  'expo/app/screens/Example.jsx', fingerprint);
const component = body => "import {Text, View, StyleSheet} from 'react-native'; " + body;

test('raw component paint follows constants, aliases, templates and style sheets', () => {
  for (const source of [
    component("export function Screen(){return <Text style={{color:'#123456'}}>Hi</Text>}"),
    component("const red='#f00'; const label={color:red}; export function Screen(){return <Text style={label}>Hi</Text>}"),
    component("const s=StyleSheet.create({label:{color:'#fff'}}); export function Screen(){return <Text style={s.label}>Hi</Text>}"),
    component("const red='ff00aa'; export function Screen(){return <View style={{backgroundColor:`#${red}`}}/>}"),
    "import * as RN from 'react-native'; export function Screen(){return <RN.Text style={{color:'#abcdef'}}>Hi</RN.Text>}",
    "import {Text as Label} from 'react-native'; export function Screen(){return <Label style={{color:'#abc'}}>Hi</Label>}",
  ]) assert.equal(scan(source).length, 1, source);
});

test('theme, actual data channels, images and dynamic values remain unresolved', () => {
  for (const source of [
    component("export function Screen(){return <Text style={{color:theme.text}}>Hi</Text>}"),
    component("export function Screen(){return <View style={{backgroundColor:user.swatch}}/>}"),
    component("export function Screen(){return <View style={{backgroundColor:statisticsPalette[type]}}/>}"),
    "export function ProviderLogo(){return <img src='https://example.test/logo#fff'/>}",
    component("export function Screen(){return <Text style={{color:'var(--text)'}}>Hi</Text>}"),
    component("export function Screen({color}){return <Text style={{color}}>Hi</Text>}"),
  ]) assert.equal(scan(source).length, 0, source);
});

test('winning styles and uncertain spreads', () => {
  for (const [body,count] of [
    ["return <Text style={[{color:'#fff'},{color:theme.text}]}>Hi</Text>",0],
    ["return <Text style={[{color:theme.text},{color:'#fff'}]}>Hi</Text>",1],
    ["return <Text style={{color:'#fff',...dynamic}}>Hi</Text>",0],
    ["return <Text style={{...dynamic,color:'#fff'}}>Hi</Text>",1],
    ["return <Text style={[{color:'#fff'},dynamic]}>Hi</Text>",0],
    ["return <View style={{backgroundColor:'#fff',background:theme.surface}}/>",0],
    ["return <View style={{borderColor:'#fff',borderTopColor:theme.a,borderRightColor:theme.b,borderBottomColor:theme.c,borderLeftColor:theme.d}}/>",0],
  ]) assert.equal(scan(component("export function Screen(){"+body+"}")).length,count,body);
});

test('SVG presentation attributes and local shadowing', () => {
  assert.equal(scan("export function Screen(){return <svg><path fill='#abc'/></svg>}").length,1);
  assert.equal(scan("export function Screen(){return <svg><path fill='#abc' style={{fill:theme.text}}/></svg>}").length,0);
  assert.equal(scan(component("export function Screen(Text){return <Text style={{color:'#fff'}}>Hi</Text>}")).length,0);
  assert.equal(scan(component("const s={color:'#fff'}; const alias=s; alias.color=theme.text; export function Screen(){return <Text style={s}>Hi</Text>}")).length,0);
  assert.equal(scan("export function Screen(){return <svg><path fill='url(#abc)'/></svg>}").length,0);
  assert.equal(scan(component("export function Screen(){return <Text style={{color:'#abc',...(selected ? theme.selected : theme.normal)}}>Hi</Text>}")).length,0);
  assert.equal(scan(component("export function Screen(){return <View style={{borderColor:'#abc',shadowColor:'#abcdef'}}/>}")).length,2);
});
