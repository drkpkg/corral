import { HardwareGpu } from '../../core/api-types';
import { t } from '../../core/i18n';
import { SchemaOption, YamlContext } from '../../shared/yaml-schema';

/** Typing the value of `spec.services.<name>.gpu.pci`. */
export function wantsPci(context: YamlContext): boolean {
  const [spec, services, , gpu] = context.path;
  return context.kind === 'value' && context.key === 'pci' && context.path.length === 4 &&
    spec === 'spec' && services === 'services' && gpu === 'gpu';
}

/** `spec.placement.member`, flow (`placement: {member: node01}`) or block; null for a group. */
export function placementMember(text: string): string | null {
  const flow = /^ {2}placement:\s*\{[^}]*\bmember:\s*["']?([A-Za-z0-9_.-]+)/m.exec(text);
  const block = /^ {2}placement:\s*(?:#.*)?\n(?:[ \t]*(?:#.*)?\n)*? {4}member:\s*["']?([A-Za-z0-9_.-]+)/m.exec(text);
  return (flow ?? block)?.[1] ?? null;
}

/**
 * The member's cards as `pci` values, quoted: unquoted, YAML 1.1 reads 0000:01:00.0 as a
 * base-60 number. Each says who holds the card already (ADR 0018).
 */
export function pciOptions(cards: HardwareGpu[], member: string): SchemaOption[] {
  return cards.flatMap((card) => {
    if (!card.pci) return [];
    const words = t().stacks.gpu;
    const holders = card.holders === null ? words.holdersUnknown
      : card.holders.length ? words.heldBy(card.holders.map((h) => h.instance).join(', ')) : words.free;
    const offers = ['physical', ...(card.render ? ['native-context'] : []), ...(card.sriov?.enabled ? ['sriov'] : []),
                    ...(Object.keys(card.mdev).length ? ['mdev'] : [])];
    return [{
      label: card.pci, insert: JSON.stringify(card.pci), shape: 'scalar' as const,
      detail: [card.vendor, card.product].filter(Boolean).join(' ') || undefined,
      info: words.info(member, holders, offers.join(', ')),
    }];
  });
}
