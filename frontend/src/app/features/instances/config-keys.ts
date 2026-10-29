import { ConfigKey } from '../../core/api-types';

/**
 * A lookup of what Incus documents about a key. Its list names some keys with placeholders:
 * `<name>` is one dotted segment (`volatile.<name>.hwaddr`), `*` is the rest of the key
 * (`user.*`, `linux.sysctl.*`). An exact key wins over a pattern (`user.user-data` over `user.*`).
 */
export function describeKeys(keys: ConfigKey[]): (key: string) => ConfigKey | null {
  const exact = new Map(keys.map((k) => [k.key, k]));
  const patterns = keys
    .filter((k) => /[<*]/.test(k.key))
    .map((about) => ({ pattern: keyPattern(about.key), about }));
  return (key) => exact.get(key) ?? patterns.find((p) => p.pattern.test(key))?.about ?? null;
}

function keyPattern(key: string): RegExp {
  const escaped = key.replace(/[.+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp(`^${escaped.replace(/<[^>]+>/g, '[^.]+').replace(/\*/g, '.+')}$`);
}
