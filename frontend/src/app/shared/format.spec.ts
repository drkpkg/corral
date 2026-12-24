import {
  firstLine,
  formatAbsolute,
  formatBitrate,
  formatBytes,
  formatCores,
  formatDuration,
  formatInZone,
  formatPercent,
  formatRate,
  formatUsedOf,
  formatWhen,
  usageLevel,
} from './format';
import { setLang } from '../core/i18n';

const T = ' ';

describe('the es-BO formats', () => {
  beforeEach(() => setLang('es'));

  it('writes sizes in binary units with a comma and a thin space', () => {
    expect(formatBytes(4.7 * 2 ** 30)).toBe(`4,7${T}GiB`);
    expect(formatBytes(200 * 2 ** 30)).toBe(`200${T}GiB`);
    expect(formatBytes(512)).toBe(`512${T}B`);
    expect(formatBytes(0)).toBe(`0${T}B`);
  });

  it('keeps unknown unknown, never zero', () => {
    expect(formatBytes(null)).toBe('—');
    expect(formatPercent(undefined)).toBe('—');
    expect(formatBitrate(null)).toBe('—');
    expect(formatCores(null, 2)).toBe('—');
  });

  it("writes a time on the clock of the host's zone and names it", () => {
    expect(formatInZone('2026-12-24T07:00:00+00:00', 'America/La_Paz')).toBe('24/12 03:00 (America/La_Paz)');
    expect(formatInZone('2026-12-24T04:00:00+00:00', 'America/La_Paz')).toBe('24/12 00:00 (America/La_Paz)');
    expect(formatInZone('2026-12-24T07:00:00+00:00', 'Not/AZone')).toBe(formatAbsolute('2026-12-24T07:00:00+00:00'));
  });

  it("cuts a command's output to its first line", () => {
    expect(firstLine('\nexited 1\nstderr')).toBe('exited 1');
    expect(firstLine(null)).toBe('');
  });

  it('says used of total in one unit', () => {
    expect(formatUsedOf(42 * 2 ** 30, 96 * 2 ** 30)).toEqual({ value: '42,0', of: `de 96,0${T}GiB` });
    expect(formatUsedOf(null, 8 * 2 ** 30).value).toBe('—');
    expect(formatUsedOf(33.6 * 2 ** 30, 1116 * 2 ** 30)).toEqual({ value: '33,6', of: `de 1116${T}GiB` });
    expect(formatUsedOf(0, 2 ** 40)).toEqual({ value: '0,0', of: `de 1,0${T}TiB` });
  });

  it('measures the network in bits', () => {
    expect(formatBitrate(310e6 / 8)).toBe(`310${T}Mbit/s`);
    expect(formatBitrate(1550)).toBe(`12,4${T}kbit/s`);
    expect(formatRate(2048)).toBe(`2,0${T}KiB/s`);
  });

  it('writes percentages and cores', () => {
    expect(formatPercent(18.24)).toBe(`18,2${T}%`);
    expect(formatCores(1, 2)).toBe('1,0 de 2');
  });

  it('is relative under a day and absolute after', () => {
    const now = new Date('2026-10-13T18:40:00Z').getTime();
    expect(formatWhen(now - 120_000, now)).toBe('hace 2 min');
    expect(formatWhen(now - 30_000, now)).toBe('hace 30 s');
    expect(formatWhen(now - 3 * 86400_000, now)).toMatch(/^\d{2}\/\d{2} \d{2}:\d{2}$/);
    expect(formatAbsolute(now)).toMatch(/\(UTC[+−]\d+\)$/);
    expect(formatDuration('2026-10-13T01:00:00Z', '2026-10-13T01:00:15.5Z')).toBe(`15,5${T}s`);
  });

  it('sets the thresholds at 75 and 90 %', () => {
    expect(usageLevel(0.74)).toBe('normal');
    expect(usageLevel(0.75)).toBe('warning');
    expect(usageLevel(0.9)).toBe('critical');
    expect(usageLevel(null)).toBe('normal');
  });
});

describe('the en-US formats', () => {
  beforeEach(() => setLang('en'));
  afterAll(() => setLang('es'));

  it('writes a decimal point and English words', () => {
    expect(formatBytes(4.7 * 2 ** 30)).toBe(`4.7${T}GiB`);
    expect(formatUsedOf(42 * 2 ** 30, 96 * 2 ** 30)).toEqual({ value: '42.0', of: `of 96.0${T}GiB` });
    expect(formatCores(1, 2)).toBe('1.0 of 2');
    const now = new Date('2026-10-13T18:40:00Z').getTime();
    expect(formatWhen(now - 120_000, now)).toBe('2 min ago');
    expect(formatWhen(now - 5_000, now)).toBe('now');
  });
});
