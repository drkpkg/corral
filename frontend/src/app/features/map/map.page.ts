import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';

import { ClusterStore } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import { formatWhen } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';
import { Tone } from '../../shared/ui/status-pill.component';
import { Edge, InstanceNode, MapFilter, layoutMap } from './map-layout';

// Literal class names: Tailwind finds them in this file.
const DOT: Record<Tone, string> = {
  success: 'fill-success', warning: 'fill-warning', danger: 'fill-danger',
  info: 'fill-info', neutral: 'fill-neutral', unknown: 'fill-unknown-bg stroke-unknown-border',
};
const BORDER: Record<Tone, string> = {
  success: 'stroke-success-border', warning: 'stroke-warning-border', danger: 'stroke-danger-border',
  info: 'stroke-info-border', neutral: 'stroke-neutral-border', unknown: 'stroke-unknown-border',
};
const ZOOM_STEP = 1.2;

interface View {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

/**
 * The cluster map (docs/design.md, "Mapa"): every member, the stacks and instances on it, the
 * routes from the ingress and the references a stack's services make to each other, drawn from
 * what the panel already reads every 15 s (ClusterStore) and the live monitor. It shows; it
 * never acts. A click opens the instance, the stack or the member.
 */
@Component({
  selector: 'corral-map',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().map.title" [description]="subtitle()">
      <button corralButton type="button" (click)="store.refresh()">{{ t().common.refresh }}</button>
    </corral-page-header>

    @if (store.error()) {
      <corral-alert tone="danger" [heading]="t().map.readFailed">
        <span>{{ store.error() }}</span>
        <button corralButton size="sm" type="button" class="ml-auto" (click)="store.refresh()">{{ t().common.retry }}</button>
      </corral-alert>
    }

    <div class="flex flex-wrap items-end gap-3">
      <corral-field [label]="t().common.project" controlId="map-project">
        <select corralControl id="map-project" class="w-48" [ngModel]="project()" (ngModelChange)="project.set($event || null)">
          <option value="">{{ t().map.all }}</option>
          @for (p of projects(); track p) { <option [value]="p">{{ p }}</option> }
        </select>
      </corral-field>
      <corral-field [label]="t().common.node" controlId="map-member">
        <select corralControl id="map-member" class="w-48" [ngModel]="member()" (ngModelChange)="member.set($event || null)">
          <option value="">{{ t().map.all }}</option>
          @for (m of memberNames(); track m) { <option [value]="m">{{ m }}</option> }
        </select>
      </corral-field>
      <label class="flex h-9 items-center gap-2 text-small">
        <input type="checkbox" [ngModel]="unmanaged()" (ngModelChange)="unmanaged.set($event)" />
        <span>{{ t().map.unmanaged }}</span>
      </label>
      <div class="ml-auto flex items-center gap-2">
        <button corralButton size="icon" type="button" [corralTooltip]="t().map.zoomIn" (click)="zoomBy(1 / ${ZOOM_STEP})">+</button>
        <button corralButton size="icon" type="button" [corralTooltip]="t().map.zoomOut" (click)="zoomBy(${ZOOM_STEP})">−</button>
        <button corralButton type="button" (click)="view.set(null)">{{ t().map.fit }}</button>
      </div>
    </div>

    @if (store.inventory(); as inv) {
      @if (inv.status === 'unknown') {
        <corral-alert tone="warning" [heading]="t().map.inventoryUnknown">{{ inv.reason }}</corral-alert>
      } @else {
        @let map = layout();
        <div class="overflow-hidden rounded-panel border border-line bg-surface">
          <svg #canvas [attr.viewBox]="viewBox()" preserveAspectRatio="xMidYMin meet"
               class="block h-[70vh] min-h-96 w-full cursor-grab touch-none select-none active:cursor-grabbing"
               role="group" [attr.aria-label]="t().map.canvas"
               (wheel)="wheel($event)" (pointerdown)="grab($event)" (pointermove)="drag($event)"
               (pointerup)="release($event)" (pointercancel)="release($event)">
            <defs>
              <marker id="map-arrow-ref" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M0,1 L9,5 L0,9 z" class="fill-ink-soft" />
              </marker>
              <marker id="map-arrow-route" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M0,1 L9,5 L0,9 z" class="fill-accent" />
              </marker>
              <marker id="map-arrow-missing" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M0,1 L9,5 L0,9 z" class="fill-danger" />
              </marker>
            </defs>

            @if (map.lane; as lane) {
              <rect [attr.x]="lane.x" [attr.y]="lane.y" [attr.width]="lane.w" [attr.height]="lane.h" rx="6"
                    class="fill-accent-soft stroke-accent-border" stroke-dasharray="4 4" />
              <text [attr.x]="lane.x + 10" [attr.y]="lane.y + 16" class="fill-accent text-meta font-semibold">{{ t().map.ingressLane }}</text>
            }

            @for (m of map.members; track m.name) {
              <g>
                <rect [attr.x]="m.x" [attr.y]="m.y" [attr.width]="m.w" [attr.height]="m.h" rx="8"
                      [class]="m.unknown ? 'fill-canvas stroke-unknown-border' : 'fill-canvas stroke-line'"
                      [attr.stroke-dasharray]="m.unknown ? '5 4' : null" />
                <g role="link" tabindex="0" class="cursor-pointer" [attr.aria-label]="t().map.node(m.name, m.label)"
                   (click)="open(['/nodes', m.name])" (keydown.enter)="open(['/nodes', m.name])">
                  <circle [attr.cx]="m.x + 16" [attr.cy]="m.y + 22" r="5" [class]="dot(m.tone)" />
                  <text [attr.x]="m.x + 28" [attr.y]="m.y + 21" class="fill-ink font-mono text-body font-semibold">{{ m.name }}</text>
                  <text [attr.x]="m.x + 28" [attr.y]="m.y + 36" class="fill-muted text-meta">{{ m.label }} · {{ t().map.count(m.count) }}</text>
                </g>
              </g>
            }

            @for (g of map.groups; track g.id) {
              <g>
                <rect [attr.x]="g.x" [attr.y]="g.y" [attr.width]="g.w" [attr.height]="g.h" rx="6"
                      [class]="g.stack ? (g.ingress ? 'fill-accent-soft stroke-accent-border' : 'fill-surface stroke-line') : 'fill-sunken stroke-line'"
                      [attr.stroke-dasharray]="g.displaced || !g.stack ? '4 3' : null" />
                @if (g.stack) {
                  <g role="link" tabindex="0" class="cursor-pointer" [attr.aria-label]="t().map.stack(g.stack)"
                     (click)="open(['/stacks', g.stack])" (keydown.enter)="open(['/stacks', g.stack])">
                    <circle [attr.cx]="g.x + 12" [attr.cy]="g.y + 13" r="4" [class]="dot(g.tone)" />
                    <text [attr.x]="g.x + 22" [attr.y]="g.y + 17" class="fill-ink text-small font-medium">{{ g.label }}</text>
                  </g>
                } @else {
                  <text [attr.x]="g.x + 10" [attr.y]="g.y + 17" class="fill-muted text-small">{{ g.label }}</text>
                }
                @if (g.drift || g.displaced || g.ingress) {
                  <text [attr.x]="g.x + g.w - 8" [attr.y]="g.y + 17" text-anchor="end"
                        [class]="g.displaced ? 'fill-warning text-meta' : 'fill-muted text-meta'">{{ g.displaced ? t().map.displaced : g.drift ? t().map.drift : t().map.ingress }}</text>
                }
              </g>
            }

            @for (e of map.edges; track e.id) {
              <path [attr.d]="e.d" fill="none" stroke-width="1.6"
                    [class]="edgeClass(e)" [class.opacity-20]="dimmedEdge(e)"
                    [attr.stroke-dasharray]="e.kind === 'ref' || e.missing ? '5 4' : null"
                    [attr.marker-end]="'url(#map-arrow-' + (e.missing ? 'missing' : e.kind) + ')'" />
            }

            @for (h of map.hosts; track h.id) {
              <a [attr.href]="h.url" target="_blank" rel="noopener" [attr.aria-label]="t().map.route(h.label)"
                 (mouseenter)="hovered.set(h.id)" (mouseleave)="hovered.set(null)" (focus)="hovered.set(h.id)" (blur)="hovered.set(null)"
                 [class.opacity-30]="dimmed(h.id)">
                <rect [attr.x]="h.x" [attr.y]="h.y" [attr.width]="h.w" [attr.height]="h.h" rx="12" class="fill-surface stroke-accent-border" />
                <text [attr.x]="h.x + h.w / 2" [attr.y]="h.y + 16" text-anchor="middle" class="fill-accent font-mono text-meta">{{ h.label }}</text>
              </a>
            }

            @for (n of map.nodes; track n.id) {
              <g role="link" tabindex="0" class="cursor-pointer transition-opacity"
                 [attr.aria-label]="t().map.instance(n.name, n.status, n.displaced)"
                 [class.opacity-30]="dimmed(n.id)"
                 (mouseenter)="hovered.set(n.id)" (mouseleave)="hovered.set(null)" (focus)="hovered.set(n.id)" (blur)="hovered.set(null)"
                 (click)="openNode(n)" (keydown.enter)="openNode(n)">
                <rect [attr.x]="n.x" [attr.y]="n.y" [attr.width]="n.w" [attr.height]="n.h" rx="5"
                      [class]="'fill-surface ' + border(n.tone)" [attr.stroke-dasharray]="n.unknown ? '4 3' : null"
                      [attr.stroke-width]="hovered() === n.id ? 2 : 1" />
                <circle [attr.cx]="n.x + 11" [attr.cy]="n.y + 14" r="4" [class]="dot(n.tone)" />
                <text [attr.x]="n.x + 21" [attr.y]="n.y + 17" class="fill-ink font-mono text-meta font-medium">{{ n.label }}</text>
                <text [attr.x]="n.x + 21" [attr.y]="n.y + 32" class="fill-muted text-meta">{{ n.meta }}</text>
                @if (n.displaced) {
                  <text [attr.x]="n.x + n.w - 8" [attr.y]="n.y + 17" text-anchor="end" class="fill-warning text-meta font-semibold">⚠</text>
                }
              </g>
            }
          </svg>
        </div>

        <div class="grid gap-4 lg:grid-cols-[1fr_2fr]">
          <corral-card [heading]="t().map.legend">
            <ul class="flex flex-col gap-2 text-small">
              <li class="flex items-center gap-3">
                <svg viewBox="0 0 40 10" class="h-2.5 w-10" aria-hidden="true"><path d="M1,5 H39" class="stroke-accent" stroke-width="2" /></svg>
                {{ t().map.legendRoute }}
              </li>
              <li class="flex items-center gap-3">
                <svg viewBox="0 0 40 10" class="h-2.5 w-10" aria-hidden="true"><path d="M1,5 H39" class="stroke-ink-soft" stroke-width="2" stroke-dasharray="5 4" /></svg>
                {{ t().map.legendRef }} (<span class="font-mono">{{ refExample }}</span>), {{ t().map.legendRefNote }}
              </li>
              <li class="flex items-center gap-3">
                <svg viewBox="0 0 40 10" class="h-2.5 w-10" aria-hidden="true"><path d="M1,5 H39" class="stroke-danger" stroke-width="2" stroke-dasharray="5 4" /></svg>
                {{ t().map.legendMissing }}
              </li>
              <li class="flex items-center gap-3">
                <svg viewBox="0 0 40 14" class="h-3.5 w-10" aria-hidden="true"><rect x="1" y="1" width="38" height="12" rx="3" class="fill-surface stroke-unknown-border" stroke-dasharray="4 3" /></svg>
                {{ t().common.noData }}
              </li>
              <li class="flex items-center gap-3">
                <span class="w-10 text-center text-warning">⚠</span>
                {{ t().map.legendDisplaced }}
              </li>
            </ul>
          </corral-card>
          <corral-card [heading]="t().map.networks">
            @if (map.networks.length) {
              <table corralTable [dense]="true">
                <thead><tr><th corralTh>{{ t().map.network }}</th><th corralTh>{{ t().common.type }}</th><th corralTh>IPv4</th><th corralTh>{{ t().map.instances }}</th></tr></thead>
                <tbody>
                  @for (n of map.networks; track n.name) {
                    <tr corralTr (mouseenter)="network.set(n.name)" (mouseleave)="network.set(null)">
                      <td corralTd class="font-mono">{{ n.name }}</td>
                      <td corralTd>{{ n.type ?? t().map.hostInterface }}</td>
                      <td corralTd class="font-mono">{{ n.ipv4 ?? '—' }}</td>
                      <td corralTd>{{ n.instances.length }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            } @else {
              <p class="text-small text-muted">{{ t().map.noNetworks }}</p>
            }
          </corral-card>
        </div>
      }
    } @else {
      <corral-empty-state [heading]="t().map.reading" />
    }
  `,
})
export class MapPage {
  protected readonly store = inject(ClusterStore);
  private readonly router = inject(Router);
  private readonly canvas = viewChild<ElementRef<SVGSVGElement>>('canvas');

  protected readonly project = signal<string | null>(null);
  protected readonly member = signal<string | null>(null);
  protected readonly unmanaged = signal(true);
  protected readonly hovered = signal<string | null>(null);
  protected readonly network = signal<string | null>(null);
  /** null: fit the whole map. */
  protected readonly view = signal<View | null>(null);
  protected readonly refExample = '${services.db.host}';
  protected readonly t = t;

  private panning: { id: number; x: number; y: number; moved: boolean } | null = null;
  /** The click that ends a drag is not a click on what lies under the pointer. */
  private dragged = false;

  constructor() {
    inject(DestroyRef).onDestroy(this.store.acquire());
  }

  private readonly filter = computed<MapFilter>(() => ({
    project: this.project(), member: this.member(), unmanaged: this.unmanaged(),
  }));

  protected readonly layout = computed(() => {
    const cpu: Record<string, number | null> = {};
    for (const row of this.store.instanceRows()) {
      cpu[row.key] = row.cpuPercent;
    }
    return layoutMap({
      members: this.store.nodes().map((n) => ({ name: n.name, status: n.status })),
      instances: this.store.inventory()?.instances ?? [],
      stacks: this.store.stacks(),
      networks: this.store.inventory()?.networks ?? null,
      cpu,
      filter: this.filter(),
    });
  });

  protected readonly viewBox = computed(() => {
    const v = this.view() ?? { x: 0, y: 0, w: this.layout().width, h: this.layout().height };
    return `${v.x} ${v.y} ${v.w} ${v.h}`;
  });

  protected readonly projects = computed(() =>
    [...new Set((this.store.inventory()?.instances ?? []).map((i) => i.project))].sort());
  protected readonly memberNames = computed(() => this.store.nodes().map((n) => n.name).sort());

  protected readonly subtitle = computed(() => {
    const at = this.store.latest()?.at ?? this.store.loadedAt();
    return t().map.updated(formatWhen(at));
  });

  /** What the hovered node or host touches, itself included; null when nothing is hovered. */
  private readonly lit = computed<Set<string> | null>(() => {
    const network = this.network();
    if (network) {
      return new Set(this.layout().networks.find((n) => n.name === network)?.instances ?? []);
    }
    const id = this.hovered();
    if (!id) {
      return null;
    }
    const lit = new Set([id]);
    for (const e of this.layout().edges) {
      if (e.from === id) lit.add(e.to);
      if (e.to === id) lit.add(e.from);
    }
    return lit;
  });

  protected dimmed(id: string): boolean {
    const lit = this.lit();
    return !!lit && !lit.has(id);
  }

  protected dimmedEdge(e: Edge): boolean {
    const lit = this.lit();
    return !!lit && !(lit.has(e.from) && lit.has(e.to));
  }

  protected dot(tone: Tone): string {
    return DOT[tone];
  }

  protected border(tone: Tone): string {
    return BORDER[tone];
  }

  protected edgeClass(e: Edge): string {
    return e.missing ? 'stroke-danger' : e.kind === 'route' ? 'stroke-accent' : 'stroke-ink-soft';
  }

  protected open(commands: string[]): void {
    if (!this.dragged) {
      void this.router.navigate(commands);
    }
  }

  protected openNode(n: InstanceNode): void {
    this.open(['/instances', n.project, n.name]);
  }

  // -- pan and zoom: the viewBox moves, the drawing does not ------------------------------------

  private current(): View {
    return this.view() ?? { x: 0, y: 0, w: this.layout().width, h: this.layout().height };
  }

  /** A client point in the drawing's coordinates. */
  private toMap(clientX: number, clientY: number): { x: number; y: number } | null {
    const svg = this.canvas()?.nativeElement;
    const matrix = svg?.getScreenCTM();
    if (!svg || !matrix) {
      return null;
    }
    const point = new DOMPoint(clientX, clientY).matrixTransform(matrix.inverse());
    return { x: point.x, y: point.y };
  }

  private zoomAround(factor: number, centre: { x: number; y: number }): void {
    const v = this.current();
    const w = Math.min(Math.max(v.w * factor, 120), this.layout().width * 4);
    const scale = w / v.w;
    this.view.set({
      x: centre.x - (centre.x - v.x) * scale,
      y: centre.y - (centre.y - v.y) * scale,
      w,
      h: v.h * scale,
    });
  }

  protected zoomBy(factor: number): void {
    const v = this.current();
    this.zoomAround(factor, { x: v.x + v.w / 2, y: v.y + v.h / 2 });
  }

  protected wheel(event: WheelEvent): void {
    const at = this.toMap(event.clientX, event.clientY);
    if (!at) {
      return;
    }
    event.preventDefault();
    this.zoomAround(event.deltaY > 0 ? ZOOM_STEP : 1 / ZOOM_STEP, at);
  }

  protected grab(event: PointerEvent): void {
    if (event.button !== 0) {
      return;
    }
    this.panning = { id: event.pointerId, x: event.clientX, y: event.clientY, moved: false };
  }

  protected drag(event: PointerEvent): void {
    const pan = this.panning;
    if (!pan || pan.id !== event.pointerId) {
      return;
    }
    if (!pan.moved && Math.hypot(event.clientX - pan.x, event.clientY - pan.y) < 4) {
      return;
    }
    if (!pan.moved) {
      (event.currentTarget as Element).setPointerCapture(event.pointerId);
    }
    const from = this.toMap(pan.x, pan.y);
    const to = this.toMap(event.clientX, event.clientY);
    if (from && to) {
      const v = this.current();
      this.view.set({ ...v, x: v.x - (to.x - from.x), y: v.y - (to.y - from.y) });
    }
    this.panning = { ...pan, x: event.clientX, y: event.clientY, moved: true };
  }

  protected release(event: PointerEvent): void {
    if (this.panning?.id === event.pointerId) {
      if (this.panning.moved) {
        this.dragged = true;
        setTimeout(() => (this.dragged = false));
      }
      this.panning = null;
    }
  }
}
