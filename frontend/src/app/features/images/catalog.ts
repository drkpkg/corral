import { RemoteImage } from '../../core/api-types';

export type ImageKind = 'container' | 'vm';

export interface CatalogFilter {
  text: string;
  os: string;
  variant: string;
  type: '' | ImageKind;
  architecture: string;
}

export const NO_FILTER: CatalogFilter = { text: '', os: '', variant: '', type: '', architecture: '' };

export function reference(image: RemoteImage): string {
  return `images:${image.alias}`;
}

export function offeredTypes(image: RemoteImage): ImageKind[] {
  return [...(image.container_size != null ? ['container' as const] : []),
          ...(image.vm_size != null ? ['vm' as const] : [])];
}

/** Incus pulls an alias for the member's own architecture, so another one cannot be pulled.
 *  Unread architectures are unknown, and Incus decides. */
export function pullable(image: RemoteImage, architectures: string[] | null | undefined): boolean {
  return !architectures || !image.architecture || architectures.includes(image.architecture);
}

/** Every word of the search appears in the image's names: `debian 13 cloud`, `noble`. */
export function matches(image: RemoteImage, text: string): boolean {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  const names = [image.os, image.release, image.release_title, image.variant, ...image.aliases]
    .filter(Boolean).join(' ').toLowerCase();
  return words.every((w) => names.includes(w));
}

export function filterCatalog(images: readonly RemoteImage[], f: CatalogFilter, except?: keyof CatalogFilter): RemoteImage[] {
  return images.filter((i) =>
    (except === 'text' || matches(i, f.text)) &&
    (except === 'os' || !f.os || i.os === f.os) &&
    (except === 'variant' || !f.variant || i.variant === f.variant) &&
    (except === 'type' || !f.type || offeredTypes(i).includes(f.type)) &&
    (except === 'architecture' || !f.architecture || i.architecture === f.architecture));
}

/** The distributions under every other filter, with how many images each has, by name. */
export function distributions(images: readonly RemoteImage[], f: CatalogFilter): { os: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const image of filterCatalog(images, f, 'os')) {
    counts.set(image.os, (counts.get(image.os) ?? 0) + 1);
  }
  return [...counts].map(([os, count]) => ({ os, count })).sort((a, b) => a.os.localeCompare(b.os));
}

export function valuesOf(images: readonly RemoteImage[], key: 'variant' | 'architecture'): string[] {
  return [...new Set(images.map((i) => i[key]).filter((v): v is string => !!v))].sort();
}
