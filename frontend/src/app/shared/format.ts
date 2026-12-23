import { now as clockNow } from '../core/clock';
import { locale, t } from '../core/i18n';

/**
 * Numbers, sizes, rates and times as the panel shows them, in the current language's locale
 * (es-BO or en-US, ADR 0019; docs/design.md, "Formats"). Comma decimal; one decimal under 100, none from 100. Binary units for
 * memory and disk, Mbit/s for the network, a thin space before the unit. Unknown is never 0:
 * a dash in tables, "Sin datos" in cards (the caller chooses).
 */

const THIN = ' ';
export const UNKNOWN = '—';

export function formatNumber(value: number, digits?: number): string {
  const decimals = digits ?? (Math.abs(value) < 100 ? 1 : 0);
  return value.toLocaleString(locale(), {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
    useGrouping: false,
  });
}

/** Bytes in binary units: "4,7 GiB". Exact zero is "0 B". */
export function formatBytes(value: number | null | undefined): string {
  if (value == null) {
    return UNKNOWN;
  }
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let amount = value;
  let unit = 0;
  while (Math.abs(amount) >= 1024 && unit < units.length - 1) {
    amount /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? Math.round(amount) : formatNumber(amount)}${THIN}${units[unit]}`;
}

/**
 * "42 de 96 GiB": both in the larger value's unit, so they compare at a glance. A use that
 * would read "0,0" in that unit steps both down: "33,6 de 1116 GiB", never "0,0 de 1,1 TiB".
 */
export function formatUsedOf(used: number | null | undefined, total: number | null | undefined) {
  if (used == null || total == null) {
    return { value: used == null ? UNKNOWN : formatBytes(used), of: total == null ? '' : t().format.of(formatBytes(total)) };
  }
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let unit = 0;
  let scale = 1;
  while (total / scale >= 1024 && unit < units.length - 1) {
    scale *= 1024;
    unit += 1;
  }
  while (used > 0 && used / scale < 0.05 && unit > 0) {
    scale /= 1024;
    unit -= 1;
  }
  return { value: formatNumber(used / scale), of: t().format.of(`${formatNumber(total / scale)}${THIN}${units[unit]}`) };
}

/** Bytes per second as bits on the wire: "310 Mbit/s", "12,4 kbit/s". */
export function formatBitrate(bytesPerSecond: number | null | undefined): string {
  if (bytesPerSecond == null) {
    return UNKNOWN;
  }
  const bits = bytesPerSecond * 8;
  if (bits >= 1e9) {
    return `${formatNumber(bits / 1e9)}${THIN}Gbit/s`;
  }
  if (bits >= 1e6) {
    return `${formatNumber(bits / 1e6)}${THIN}Mbit/s`;
  }
  return `${formatNumber(bits / 1e3)}${THIN}kbit/s`;
}

/** Disk I/O stays in bytes: "1,2 MiB/s". */
export function formatRate(bytesPerSecond: number | null | undefined): string {
  return bytesPerSecond == null ? UNKNOWN : `${formatBytes(bytesPerSecond)}/s`;
}

export function formatPercent(value: number | null | undefined): string {
  return value == null ? UNKNOWN : `${formatNumber(value)}${THIN}%`;
}

/** CPU in cores used: "0,3"; with a limit, "1,0 de 2". */
export function formatCores(value: number | null | undefined, limit?: number | null): string {
  if (value == null) {
    return UNKNOWN;
  }
  return limit ? `${formatNumber(value)} ${t().format.of(formatNumber(limit, 0))}` : formatNumber(value);
}

function toDate(when: string | number | null | undefined): Date | null {
  if (when == null || when === '') {
    return null;
  }
  const date = new Date(when);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** The full date, time and zone, for a tooltip: "13/10/2026 01:41 (UTC−4)". */
export function formatAbsolute(when: string | number | null | undefined): string {
  const date = toDate(when);
  if (!date) {
    return UNKNOWN;
  }
  const offset = -date.getTimezoneOffset() / 60;
  const zone = `UTC${offset >= 0 ? '+' : '−'}${Math.abs(offset)}`;
  const day = date.toLocaleDateString(locale(), { day: '2-digit', month: '2-digit', year: 'numeric' });
  const time = date.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', hour12: false });
  return `${day} ${time} (${zone})`;
}

/**
 * A time on the wall clock of `zone`, with its name: "24/12 03:00 (America/La_Paz)". A schedule is
 * written in the zone of corral's host, which the browser may not share. A zone the browser does
 * not know gives the browser's own time and says so.
 */
export function formatInZone(when: string | number | null | undefined, zone: string | null | undefined): string {
  const date = toDate(when);
  if (!date) {
    return UNKNOWN;
  }
  if (!zone) {
    return formatAbsolute(when);
  }
  try {
    const day = date.toLocaleDateString(locale(), { day: '2-digit', month: '2-digit', timeZone: zone });
    const time = date.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: zone });
    return `${day} ${time} (${zone})`;
  } catch {
    return formatAbsolute(when);
  }
}

/** The first line of a text from the backend that may carry a command's output. */
export function firstLine(text: string | null | undefined): string {
  return (text ?? '').trim().split('\n', 1)[0].trim();
}

/**
 * Relative under 24 h ("hace 2 min"), absolute after ("13/10 18:40"). Without `now` it reads the
 * clock, so the age shown in a template or a `computed` keeps counting.
 */
export function formatWhen(when: string | number | null | undefined, now = clockNow()): string {
  const date = toDate(when);
  if (!date) {
    return UNKNOWN;
  }
  const seconds = Math.round((now - date.getTime()) / 1000);
  if (seconds >= 0 && seconds < 86400) {
    const words = t().format;
    if (seconds < 10) {
      return words.now;
    }
    if (seconds < 60) {
      return words.secondsAgo(seconds);
    }
    if (seconds < 3600) {
      return words.minutesAgo(Math.floor(seconds / 60));
    }
    return words.hoursAgo(Math.floor(seconds / 3600));
  }
  const day = date.toLocaleDateString(locale(), { day: '2-digit', month: '2-digit' });
  const time = date.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', hour12: false });
  return `${day} ${time}`;
}

/** Seconds between two timestamps: "4,2 s". */
export function formatDuration(start: string | null, end: string | null): string {
  const a = toDate(start);
  const b = toDate(end);
  if (!a || !b) {
    return '';
  }
  return `${formatNumber((b.getTime() - a.getTime()) / 1000)}${THIN}s`;
}

/** The ingress stack a member derives (backend/domains/ingress/template.py, stack_name). */
export function ingressStackName(member: string): string {
  return 'ingress-' + member.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '');
}

/** Threshold of a usage share (docs/design.md): under 75 % normal, 75–89 % warning, 90 % on
 * critical. */
export type Level = 'normal' | 'warning' | 'critical';
export function usageLevel(share: number | null | undefined): Level {
  if (share == null) {
    return 'normal';
  }
  return share >= 0.9 ? 'critical' : share >= 0.75 ? 'warning' : 'normal';
}
