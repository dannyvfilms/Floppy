import React from 'react';
import { Host, HStack, Picker, Text } from '@expo/ui/swift-ui';
import { frame, pickerStyle, tag } from '@expo/ui/swift-ui/modifiers';

// The system wheels for the Tracking date rows, as in iOS Calendar: hour, minute, second and AM or PM for the
// time (the seconds wheel is ours), and month and year behind the calendar's month button. Each host is
// given its final size up front; a matchContents host measures after it first draws and the panel jumped.
const range = (count, start = 0) => Array.from({ length: count }, (_, index) => start + index);
const pad = value => String(value).padStart(2, '0');

function Wheel({ value, onChange, items, width }) {
  return <Picker selection={String(value)} onSelectionChange={next => onChange(next)}
    modifiers={[pickerStyle('wheel'), frame({ width, height: 170 })]}>
    {items.map(item => <Text key={item.value} modifiers={[tag(String(item.value))]}>{item.label}</Text>)}
  </Picker>;
}

export function renderTimeWheels({ date, onChange, use12Hour = true }) {
  const pm = date.getHours() >= 12;
  const hour = use12Hour ? (date.getHours() % 12 || 12) : date.getHours();
  const set = (nextHour, minute, second, nextPm) => {
    const next = new Date(date);
    next.setHours(use12Hour ? (nextHour % 12) + (nextPm ? 12 : 0) : nextHour, minute, second, 0);
    onChange(next);
  };
  return <Host style={{ width: 320, height: 170 }}>
    <HStack spacing={0}>
      <Wheel width={80} value={hour} items={(use12Hour ? range(12, 1) : range(24)).map(value => ({ value, label: use12Hour ? String(value) : pad(value) }))}
        onChange={next => set(Number(next), date.getMinutes(), date.getSeconds(), pm)} />
      <Wheel width={80} value={date.getMinutes()} items={range(60).map(value => ({ value, label: pad(value) }))}
        onChange={next => set(hour, Number(next), date.getSeconds(), pm)} />
      <Wheel width={80} value={date.getSeconds()} items={range(60).map(value => ({ value, label: pad(value) }))}
        onChange={next => set(hour, date.getMinutes(), Number(next), pm)} />
      {use12Hour ? <Wheel width={80} value={pm ? 'PM' : 'AM'} items={[{ value: 'AM', label: 'AM' }, { value: 'PM', label: 'PM' }]}
        onChange={next => set(hour, date.getMinutes(), date.getSeconds(), next === 'PM')} /> : null}
    </HStack>
  </Host>;
}

const MONTHS = Array.from({ length: 12 }, (_, month) => new Intl.DateTimeFormat(undefined, { month: 'long' }).format(new Date(2024, month, 1)));

export function renderMonthYearWheels({ year, month, onChange }) {
  const years = range(201, 1950).map(value => ({ value, label: String(value) }));
  return <Host style={{ width: 309, height: 170 }}>
    <HStack spacing={0}>
      <Wheel width={170} value={month} items={MONTHS.map((label, value) => ({ value, label }))}
        onChange={next => onChange(year, Number(next))} />
      <Wheel width={120} value={year} items={years} onChange={next => onChange(Number(next), month)} />
    </HStack>
  </Host>;
}

// A system wheel of numbers for the rating scale rows (a criterion's value, and the minimum and maximum
// in the scale editor), the same control as the date and time wheels above.
export function renderNumberWheel({ value, min, max, step, onChange }) {
  const count = Math.round((max - min) / step) + 1;
  const items = range(count).map(index => {
    const number = Number((min + index * step).toFixed(2));
    return { value: number, label: Number.isInteger(number) ? String(number) : number.toFixed(1) };
  });
  const current = Number(Math.min(max, Math.max(min, value)).toFixed(2));
  return <Host style={{ width: 160, height: 170 }}>
    <HStack spacing={0}>
      <Wheel width={160} value={current} items={items} onChange={next => onChange(Number(next))} />
    </HStack>
  </Host>;
}
