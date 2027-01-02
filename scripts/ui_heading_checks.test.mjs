import test from 'node:test';
import assert from 'node:assert/strict';
import { parse } from '@babel/parser';
import { fingerprint } from './ui_patterns.mjs';
import { headingFindings } from './ui_heading_checks.mjs';

const findings = source => headingFindings(parse(source, {
  sourceType: 'module', plugins: ['jsx', 'typescript']
}).program, 'frontend/pages/Example.jsx', fingerprint);
const ids = source => findings(source).map(f => f.id);

for (const [name, source, expected] of [
  ['sheet Back nested through views', '<RatingSheet title="Rank"><View><View><PageBack onPress={pop}/></View></View></RatingSheet>', ['sheet']],
  ['sheet Back under section and aliased import', 'import { PageBack as Prev } from "./PageBack"; const A = () => <RatingSheet title="Rank"><Section><View><Prev/></View></Section></RatingSheet>', ['sheet']],
  ['sheet raw accessible Back', '<RatingSheet title="Rank"><View><Pressable accessibilityLabel="Back to Summary" onPress={pop}/></View></RatingSheet>', ['sheet']],
  ['sheet repeated variable title', 'const A = ({ title }) => { const heading = title; return <RatingSheet title={title}><View><SectionHeading>{heading}</SectionHeading></View></RatingSheet> }', ['sheet']],
  ['sheet repeated styled heading', 'const A = ({ title }) => <RatingSheet title={title}><View><Text style={styles.heading}>{title}</Text></View></RatingSheet>', ['sheet']],
  ['equal literal title needs scope review', '<RatingSheet title="Music Streaks"><Text accessibilityRole="header">Music Streaks</Text></RatingSheet>', []],
  ['local wrapper renders Back', 'const Prev = () => <View><PageBack/></View>; const A = () => <RatingSheet title="Rank"><Prev/></RatingSheet>', ['sheet']],
  ['nested wrapper renders Back', 'const Prev = () => <PageBack/>; const Wrapper = () => <View><Prev/></View>; const A = () => <RatingSheet title="Rank"><Wrapper/></RatingSheet>', ['sheet']],
  ['distinct bound chart title with same text', 'const A = ({title, chartTitle}) => <RatingSheet title={title}><Section><SectionHeading>{chartTitle}</SectionHeading></Section></RatingSheet>', []],
  ['same translation key repeats', 'const A = () => <RatingSheet title={t("rank.title")}><Text accessibilityRole="header">{t("rank.title")}</Text></RatingSheet>', ['sheet']],
  ['bound title under section repeats', 'const A = ({title}) => <RatingSheet title={title}><Section><SectionHeading>{title}</SectionHeading></Section></RatingSheet>', ['sheet']],
  ['duplicate Back through wrappers', '<Screen><PageBack/><View><PageBack/></View></Screen>', ['navigation']],
  ['duplicate Back alias and raw button', 'import { PageBack as Prev } from "./PageBack"; const A = () => <Screen><Prev/><View><button>Back</button></View></Screen>', ['navigation']],
  ['duplicate page headings', '<Screen><PageHeading title="Library"/><View><PageHeading title="Library"/></View></Screen>', ['navigation']],
  ['duplicate section heading variables', 'const A = ({ title }) => { const label = title; return <View><SectionHeading>{title}</SectionHeading><View><SectionHeading>{label}</SectionHeading></View></View> }', ['group']],
  ['duplicate section heading style', '<View><Text style={styles.sectionTitle}>Activity</Text><View><Text style={styles.heading}>Activity</Text></View></View>', ['group']],
  ['different page titles', '<Screen><PageHeading title="Library"/><View><h1>Progress</h1></View></Screen>', ['navigation']],
  ['sheet Back provided as prop', '<AdaptivePresentationSheet title="Rank" back={{ onPress: pop }}><View><SectionHeading>Recent</SectionHeading></View></AdaptivePresentationSheet>', []],
  ['sheet nested heading different title', 'const A = ({title}) => <RatingSheet title={title}><Section><SectionHeading>Details</SectionHeading></Section></RatingSheet>', []],
  ['sheet conditional title differs', '<RatingSheet title="Rank">{ready ? <SectionHeading>Recent</SectionHeading> : <SectionHeading>Empty</SectionHeading>}</RatingSheet>', []],
  ['page claim plus visible Back', '<Screen><PageBack claimOnly/><PageBack/></Screen>', []],
  ['two separate sheets', '<View><RatingSheet title="One"><SectionHeading>Details</SectionHeading></RatingSheet><RatingSheet title="Two"><SectionHeading>Details</SectionHeading></RatingSheet></View>', []],
  ['conditional duplicate section title', '<View>{ready && <SectionHeading>Recent</SectionHeading>}{!ready && <SectionHeading>Recent</SectionHeading>}</View>', []],
  ['presenter owns Back and title', '<RatingSheet title="Rank" back={pop}><SectionHeading>Recent</SectionHeading></RatingSheet>', []],
  ['presenter implementation Back is not a body Back', 'const RatingSheet = () => <View><PageBack/></View>; const Wrapper = () => <RatingSheet/>; const A = () => <RatingSheet><Wrapper/></RatingSheet>', []],
  ['body Back beside nested presenter still detected', 'const RatingSheet = () => <View><PageBack/></View>; const A = () => <RatingSheet><View><RatingSheet/><PageBack/></View></RatingSheet>', ['sheet']],
  ['nested presenter title belongs to its own sheet', 'const A = ({title}) => <RatingSheet title={title}><RatingSheet title="Details"><SectionHeading>{title}</SectionHeading></RatingSheet></RatingSheet>', []],
  ['nested presenter repeated title still detected', 'const A = ({title}) => <RatingSheet title="Summary"><RatingSheet title={title}><SectionHeading>{title}</SectionHeading></RatingSheet></RatingSheet>', ['sheet']],
  ['claim only does not draw Back', '<RatingSheet title="Rank"><PageBack claimOnly/></RatingSheet>', []],
  ['exclusive Back branches', '<Screen>{compact ? <PageBack/> : <button>Back</button>}</Screen>', []],
  ['exclusive inverse Back branches', '<Screen>{compact && <PageBack/>}{!compact && <button>Back</button>}</Screen>', []],
  ['separate screens', 'const A = () => <Screen><PageBack/></Screen>; const B = () => <Screen><PageBack/></Screen>', []],
  ['separate sections', '<Screen><PageHeading title="Library"/><Section><SectionHeading>Recent</SectionHeading></Section><Section><SectionHeading>Recent</SectionHeading></Section></Screen>', []],
  ['early return Back', 'function A({x}) { if (x) return <PageBack/>; return <View><PageBack/></View> }', []],
  ['early return titles', 'function A({x}) { if (x) return <PageHeading title="One"/>; return <PageHeading title="Two"/> }', []],
  ['early return sheet choices', 'function A({x}) { if (!x) return <RatingSheet title="One"/>; return <RatingSheet title="Two"/> }', []],
  ['distinct early return branches', 'function A({step}) { if (step.kind === "review") return <PageBack/>; if (step.kind === "match") return <PageBack/>; return null }', []],
  ['exclusive titles', '<Screen>{ready ? <PageHeading title="Library"/> : <PageHeading title="Loading"/>}</Screen>', []],
  ['different section titles', '<View><SectionHeading>Recent</SectionHeading><SectionHeading>Popular</SectionHeading></View>', []],
]) test(name, () => assert.deepEqual(ids(source), expected));

test('keys survive whitespace and comment changes', () => {
  const a = findings('<RatingSheet title="Rank"><View><PageBack onPress={pop}/></View></RatingSheet>');
  const b = findings('<RatingSheet title="Rank">\n<View>{/* comment */}<PageBack\n onPress={pop} /></View>\n</RatingSheet>');
  assert.equal(a[0].key, b[0].key);
});
