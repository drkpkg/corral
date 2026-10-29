import { setLang } from '../../core/i18n';
import { yamlContext } from '../../shared/yaml-schema';
import { pciOptions, placementMember, wantsPci } from './gpu-suggestions';

const CARD = {
  pci: '0000:01:00.0', vendor: 'Intel Corporation', product: 'Arc A380', driver: 'xe', render: 'renderD128',
  sriov: { enabled: 2, maximum: 7 }, mdev: {},
  holders: [{ instance: 'default/jellyfin', kind: 'container' as const, type: 'physical', running: true }],
};

function at(doc: string) {
  const offset = doc.indexOf('¦');
  return yamlContext(doc.replace('¦', ''), offset)!;
}

describe('the manifest editor\'s GPU suggestions', () => {
  beforeEach(() => setLang('es'));

  it('reads the placement member, flow or block, and none for a group', () => {
    expect(placementMember('spec:\n  placement: {member: node01}\n')).toBe('node01');
    expect(placementMember('spec:\n  placement:\n    # where\n    member: "gb"\n')).toBe('gb');
    expect(placementMember('spec:\n  placement: {group: default}\n')).toBeNull();
    expect(placementMember('spec:\n  services:\n    web:\n      member: x\n')).toBeNull();
  });

  it('answers only a service gpu\'s pci', () => {
    expect(wantsPci(at('spec:\n  services:\n    web:\n      gpu:\n        pci: ¦'))).toBe(true);
    expect(wantsPci(at('spec:\n  services:\n    web:\n      gpu:\n        type: ¦'))).toBe(false);
    expect(wantsPci(at('spec:\n  services:\n    web:\n      incus:\n        pci: ¦'))).toBe(false);
  });

  it('offers each card quoted, with its model, what it offers and who holds it', () => {
    const [option] = pciOptions([CARD, { ...CARD, pci: null }], 'node01');
    expect(pciOptions([CARD], 'node01')).toHaveLength(1);
    expect(option.label).toBe('0000:01:00.0');
    expect(option.insert).toBe('"0000:01:00.0"');
    expect(option.detail).toBe('Intel Corporation Arc A380');
    expect(option.info).toBe('GPU de node01: en uso por default/jellyfin. Ofrece physical, native-context, sriov.');
    expect(pciOptions([{ ...CARD, holders: null }], 'n')[0].info).toContain('en uso: desconocido');
  });
});
