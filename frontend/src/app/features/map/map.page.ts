import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  inject,
  signal,
  viewChild,
  WritableSignal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';

import { ClusterStore } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import { formatPercent, formatWhen, usageLevel } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';
import { Shape, Tone } from '../../shared/ui/status-pill.component';
import {
  Box,
  Edge,
  GroupBox,
  HostNode,
  InstanceNode,
  InstanceUsage,
  MEMBER_HEADER,
  MapFilter,
  MemberBox,
  layoutMap,
} from './map-layout';

// Literal class names: Tailwind finds them in this file.
const FILL: Record<Tone, string> = {
  success: 'fill-success', warning: 'fill-warning', danger: 'fill-danger',
  info: 'fill-info', neutral: 'fill-neutral', unknown: 'fill-unknown',
};
const STROKE: Record<Tone, string> = {
  success: 'stroke-success', warning: 'stroke-warning', danger: 'stroke-danger',
  info: 'stroke-info', neutral: 'stroke-neutral', unknown: 'stroke-unknown',
};
const BAR = { normal: 'fill-accent', warning: 'fill-warning', critical: 'fill-danger' } as const;
const ZOOM_STEP = 1.2;
/** The widest view a search or a selection from the panel centres at. */
const FOCUS_WIDTH = 1100;

interface View {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

interface Glyph {
  readonly d: string;
  readonly cls: string;
}

type Selection =
  | { readonly kind: 'instance'; readonly node: InstanceNode }
  | { readonly kind: 'group'; readonly group: GroupBox }
  | { readonly kind: 'member'; readonly member: MemberBox }
  | { readonly kind: 'host'; readonly host: HostNode };

/** A status shape (docs/design.md, "Estados") as one path centred on (x, y). */
function glyph(shape: Shape, tone: Tone, x: number, y: number): Glyph {
  const filled = FILL[tone];
  const stroked = `fill-none ${STROKE[tone]}`;
  switch (shape) {
    case 'dot':
      return { d: `M${x - 4},${y}a4,4 0 1,0 8,0a4,4 0 1,0 -8,0`, cls: filled };
    case 'square':
      return { d: `M${x - 3.5},${y - 3.5}h7v7h-7z`, cls: filled };
    case 'pause':
      return { d: `M${x - 2},${y - 3.5}v7M${x + 2},${y - 3.5}v7`, cls: stroked };
    case 'spin':
      return { d: `M${x},${y - 4}a4,4 0 1,1 -4,4`, cls: `${stroked} corral-spin` };
    case 'cross':
      return { d: `M${x - 3},${y - 3}l6,6M${x + 3},${y - 3}l-6,6`, cls: stroked };
    case 'triangle':
      return { d: `M${x},${y - 4}L${x + 4.5},${y + 3.5}H${x - 4.5}z`, cls: filled };
    case 'check':
      return { d: `M${x - 3.5},${y}l2.3,2.3l4.7,-5`, cls: stroked };
    default:
      return { d: `M${x - 3.6},${y}a3.6,3.6 0 1,0 7.2,0a3.6,3.6 0 1,0 -7.2,0`, cls: stroked };
  }
}

/**
 * The cluster map (docs/design.md, "Mapa"): every member, the stacks and instances on it, the
 * routes from the ingress and the references a stack's services make to each other, drawn from
 * what the panel already reads every 15 s (ClusterStore) and the live monitor. It shows; it
 * never acts. A click selects and the side panel tells what it is and what it touches; a double
 * click, or the panel's button, opens the instance, the stack or the member.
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

    <div class="flex flex-wrap items-center gap-2">
      <div class="w-full sm:w-72">
        <input corralControl type="search" [placeholder]="t().map.search" [attr.aria-label]="t().map.search"
               [ngModel]="query()" (ngModelChange)="query.set($event)" (keydown.enter)="findFirst()" (keydown.escape)="query.set('')" />
      </div>
      <div class="w-44">
        <select corralControl [attr.aria-label]="t().common.project" [ngModel]="project() ?? ''" (ngModelChange)="filterBy(project, $event)">
          <option value="">{{ t().map.allProjects }}</option>
          @for (p of projects(); track p) { <option [value]="p">{{ p }}</option> }
        </select>
      </div>
      <div class="w-44">
        <select corralControl [attr.aria-label]="t().common.node" [ngModel]="member() ?? ''" (ngModelChange)="filterBy(member, $event)">
          <option value="">{{ t().map.allNodes }}</option>
          @for (m of memberNames(); track m) { <option [value]="m">{{ m }}</option> }
        </select>
      </div>
      <label class="flex h-9 items-center gap-2 px-1 text-small">
        <input type="checkbox" [ngModel]="unmanaged()" (ngModelChange)="unmanaged.set($event); view.set(null)" />
        <span>{{ t().map.unmanaged }}</span>
      </label>
      @if (query().trim()) {
        <span class="text-small" [class]="matches().size ? 'text-muted' : 'text-warning'">
          {{ matches().size ? t().map.matches(matches().size) : t().map.noMatches }}
        </span>
      }
    </div>

    @if (store.inventory(); as inv) {
      @if (inv.status === 'unknown') {
        <corral-alert tone="warning" [heading]="t().map.inventoryUnknown">{{ inv.reason }}</corral-alert>
      } @else {
        @let map = layout();
        <div class="grid gap-4 lg:grid-cols-[minmax(0,1fr)_21rem]">
          <div class="relative h-[calc(100dvh-11.5rem)] min-h-[28rem] overflow-hidden rounded-panel border border-line bg-canvas">
            <svg #canvas [attr.viewBox]="viewBox()" preserveAspectRatio="xMidYMid meet"
                 class="block size-full cursor-grab touch-none select-none active:cursor-grabbing"
                 role="group" [attr.aria-label]="t().map.canvas"
                 (wheel)="wheel($event)" (pointerdown)="grab($event)" (pointermove)="drag($event)"
                 (pointerup)="release($event)" (pointercancel)="release($event)" (keydown.escape)="selected.set(null)">
              <defs>
                <pattern id="map-grid" width="20" height="20" patternUnits="userSpaceOnUse">
                  <circle cx="1" cy="1" r="1" class="fill-line" />
                </pattern>
                <pattern id="map-stripes" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                  <rect width="4" height="4" class="fill-sunken" />
                  <path d="M0,0V4" class="stroke-line-strong" stroke-width="1.5" />
                </pattern>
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

              <rect x="-20000" y="-20000" width="40000" height="40000" fill="url(#map-grid)" (click)="clear()" />

              @if (map.lane; as lane) {
                <rect [attr.x]="lane.x" [attr.y]="lane.y" [attr.width]="lane.w" [attr.height]="lane.h" rx="10"
                      class="fill-accent-soft stroke-accent-border" stroke-dasharray="5 4" (click)="clear()" />
                <text [attr.x]="lane.x + 14" [attr.y]="lane.y + 20" class="fill-accent text-meta font-semibold uppercase tracking-wider">{{ t().map.ingressLane }}</text>
              }

              @for (m of map.members; track m.name) {
                <g [class.opacity-40]="dimmedBox(m.nodes, m.id)" class="transition-opacity">
                  <rect [attr.x]="m.x" [attr.y]="m.y" [attr.width]="m.w" [attr.height]="m.h" rx="12"
                        [class]="m.unknown ? 'fill-surface stroke-unknown-border' : 'fill-surface ' + (isSelected(m.id) ? 'stroke-accent' : 'stroke-line')"
                        [attr.stroke-width]="isSelected(m.id) ? 2 : 1"
                        [attr.stroke-dasharray]="m.unknown ? '5 4' : null" (click)="clear()" />
                  <g role="button" tabindex="0" class="corral-map-item cursor-pointer" [attr.aria-label]="t().map.node(m.name, m.label)"
                     [attr.aria-pressed]="isSelected(m.id)"
                     (click)="select(m.id, $event)" (dblclick)="open(['/nodes', m.name])" (keydown.enter)="select(m.id)"
                     (mouseenter)="hovered.set(m.id)" (mouseleave)="hovered.set(null)">
                    <rect [attr.x]="m.x + 1" [attr.y]="m.y + 1" [attr.width]="m.w - 2" [attr.height]="memberHeader - 8" rx="11" class="fill-surface" />
                    @let mg = glyphOf(m.shape, m.tone, m.x + 20, m.y + 23);
                    <path [attr.d]="mg.d" [class]="mg.cls" stroke-width="1.8" stroke-linecap="round" />
                    <text [attr.x]="m.x + 34" [attr.y]="m.y + 28" class="fill-ink font-mono text-body font-semibold">{{ m.name }}</text>
                    <text [attr.x]="m.x + m.w - 16" [attr.y]="m.y + 28" text-anchor="end" class="fill-muted text-meta">{{ m.label }} · {{ t().map.count(m.count) }}</text>
                    @for (bar of memberBars(m); track bar.label) {
                      <text [attr.x]="bar.x" [attr.y]="m.y + 50" class="fill-muted text-meta">{{ bar.label }}</text>
                      <text [attr.x]="bar.x + bar.w" [attr.y]="m.y + 50" text-anchor="end" class="fill-ink-soft text-meta font-medium">{{ percent(bar.share) }}</text>
                      @if (bar.share === null) {
                        <rect [attr.x]="bar.x" [attr.y]="m.y + 56" [attr.width]="bar.w" height="4" rx="2" class="fill-none stroke-line-strong" stroke-dasharray="2 2" />
                      } @else {
                        <rect [attr.x]="bar.x" [attr.y]="m.y + 56" [attr.width]="bar.w" height="4" rx="2" class="fill-sunken" />
                        <rect [attr.x]="bar.x" [attr.y]="m.y + 56" [attr.width]="barWidth(bar.share, bar.w)" height="4" rx="2" [class]="barClass(bar.share)" />
                      }
                    }
                  </g>
                  <path [attr.d]="'M' + (m.x + 12) + ',' + (m.y + memberHeader - 6) + 'H' + (m.x + m.w - 12)" class="stroke-line-soft" />
                </g>
              }

              @for (g of map.groups; track g.id) {
                <g [class.opacity-40]="dimmedBox(g.nodes, g.id)" class="transition-opacity">
                  <rect [attr.x]="g.x" [attr.y]="g.y" [attr.width]="g.w" [attr.height]="g.h" rx="8"
                        [class]="groupClass(g)" [attr.stroke-width]="isSelected(g.id) ? 2 : 1"
                        [attr.stroke-dasharray]="g.displaced || !g.stack ? '4 3' : null" />
                  <g role="button" tabindex="0" class="corral-map-item cursor-pointer" [attr.aria-label]="g.stack ? t().map.stack(g.stack) : g.label"
                     [attr.aria-pressed]="isSelected(g.id)"
                     (click)="select(g.id, $event)" (dblclick)="g.stack && open(['/stacks', g.stack])" (keydown.enter)="select(g.id)"
                     (mouseenter)="hovered.set(g.id)" (mouseleave)="hovered.set(null)">
                    <rect [attr.x]="g.x + 1" [attr.y]="g.y + 1" [attr.width]="g.w - 2" height="28" rx="7" fill="transparent" />
                    @if (g.stack) {
                      @let gg = glyphOf(g.shape, g.tone, g.x + 15, g.y + 16);
                      <path [attr.d]="gg.d" [class]="gg.cls" stroke-width="1.8" stroke-linecap="round" />
                      <text [attr.x]="g.x + 27" [attr.y]="g.y + 20" class="fill-ink text-small font-semibold">{{ g.label }}</text>
                    } @else {
                      <text [attr.x]="g.x + 12" [attr.y]="g.y + 20" class="fill-muted text-small font-medium">{{ g.label }}</text>
                    }
                    @if (badgeOf(g); as badge) {
                      <rect [attr.x]="g.x + g.w - 8 - badge.w" [attr.y]="g.y + 7" [attr.width]="badge.w" height="18" rx="9" [class]="badge.box" />
                      <text [attr.x]="g.x + g.w - 8 - badge.w / 2" [attr.y]="g.y + 20" text-anchor="middle" [class]="badge.text">{{ badge.label }}</text>
                    }
                  </g>
                </g>
              }

              @for (e of map.edges; track e.id) {
                <path [attr.d]="e.d" fill="none" class="pointer-events-none transition-opacity"
                      [class]="edgeClass(e)" [class.opacity-15]="dimmedEdge(e)"
                      [attr.stroke-width]="litEdge(e) ? 2.4 : 1.6"
                      [attr.stroke-dasharray]="e.kind === 'ref' || e.missing ? '5 4' : null"
                      [attr.marker-end]="'url(#map-arrow-' + (e.missing ? 'missing' : e.kind) + ')'" />
              }

              @for (h of map.hosts; track h.id) {
                <g role="button" tabindex="0" class="corral-map-item cursor-pointer transition-opacity" [attr.aria-label]="t().map.route(h.host)"
                   [attr.aria-pressed]="isSelected(h.id)" [class.opacity-30]="dimmed(h.id)"
                   (click)="select(h.id, $event)" (keydown.enter)="select(h.id)"
                   (mouseenter)="hovered.set(h.id)" (mouseleave)="hovered.set(null)">
                  <title>{{ h.url }}</title>
                  <rect [attr.x]="h.x" [attr.y]="h.y" [attr.width]="h.w" [attr.height]="h.h" rx="14"
                        [class]="isSelected(h.id) ? 'fill-accent-soft stroke-accent' : 'fill-surface stroke-accent-border'"
                        [attr.stroke-width]="isSelected(h.id) ? 2 : 1" />
                  <path [attr.d]="globe(h.x + 16, h.y + h.h / 2)" class="fill-none stroke-accent" stroke-width="1.2" />
                  <text [attr.x]="h.x + 30" [attr.y]="h.y + 18" class="fill-accent font-mono text-meta font-medium">{{ h.label }}</text>
                </g>
              }

              @for (n of map.nodes; track n.id) {
                <g role="button" tabindex="0" class="corral-map-item cursor-pointer transition-opacity"
                   [attr.aria-label]="t().map.instance(n.name, n.status, n.displaced, n.copy)" [attr.aria-pressed]="isSelected(n.id)"
                   [class.opacity-30]="dimmed(n.id)"
                   (mouseenter)="hovered.set(n.id)" (mouseleave)="hovered.set(null)"
                   (click)="select(n.id, $event)" (dblclick)="openNode(n)" (keydown.enter)="select(n.id)">
                  <title>{{ t().map.nodeTitle(n.name, n.status, percent(n.cpu), n.memoryUnlimited ? t().map.noLimit : percent(n.memory)) }}</title>
                  <rect [attr.x]="n.x" [attr.y]="n.y" [attr.width]="n.w" [attr.height]="n.h" rx="7"
                        [class]="nodeClass(n)" [attr.stroke-dasharray]="n.unknown ? '4 3' : null"
                        [attr.stroke-width]="isSelected(n.id) ? 2 : 1" />
                  @let ng = glyphOf(n.shape, n.tone, n.x + 15, n.y + 17);
                  <path [attr.d]="ng.d" [class]="ng.cls" stroke-width="1.8" stroke-linecap="round" />
                  <text [attr.x]="n.x + 27" [attr.y]="n.y + 21" class="fill-ink font-mono text-small font-medium">{{ n.label }}</text>
                  <rect [attr.x]="n.x + n.w - 32" [attr.y]="n.y + 9" width="24" height="16" rx="4" class="fill-sunken" />
                  <text [attr.x]="n.x + n.w - 20" [attr.y]="n.y + 21" text-anchor="middle" class="fill-ink-soft font-mono text-meta">{{ n.kind }}</text>
                  @if (n.displaced) {
                    <text [attr.x]="n.x + n.w - 38" [attr.y]="n.y + 21" text-anchor="end" class="fill-warning text-meta font-semibold">⚠</text>
                  }
                  <text [attr.x]="n.x + 27" [attr.y]="n.y + 38" class="fill-muted text-meta">{{ n.meta }}</text>
                  @for (bar of nodeBars(n); track $index) {
                    @if (bar.unlimited) {
                      <rect [attr.x]="bar.x" [attr.y]="n.y + n.h - 11" [attr.width]="bar.w" height="3" rx="1.5" fill="url(#map-stripes)" />
                    } @else if (bar.share === null) {
                      <rect [attr.x]="bar.x" [attr.y]="n.y + n.h - 11" [attr.width]="bar.w" height="3" rx="1.5" class="fill-none stroke-line" stroke-dasharray="2 2" />
                    } @else {
                      <rect [attr.x]="bar.x" [attr.y]="n.y + n.h - 11" [attr.width]="bar.w" height="3" rx="1.5" class="fill-sunken" />
                      <rect [attr.x]="bar.x" [attr.y]="n.y + n.h - 11" [attr.width]="barWidth(bar.share, bar.w)" height="3" rx="1.5" [class]="barClass(bar.share)" />
                    }
                  }
                </g>
              }
            </svg>

            <div class="absolute right-3 bottom-3 flex items-center gap-1 rounded-card border border-line bg-surface p-1 shadow-raised">
              <button corralButton="ghost" size="icon" type="button" [corralTooltip]="t().map.zoomOut" (click)="zoomBy(${ZOOM_STEP})">−</button>
              <button corralButton="ghost" size="icon" type="button" [corralTooltip]="t().map.zoomIn" (click)="zoomBy(1 / ${ZOOM_STEP})">+</button>
              <button corralButton="ghost" size="sm" type="button" (click)="view.set(null)">{{ t().map.fit }}</button>
            </div>
          </div>

          <aside class="flex flex-col overflow-hidden rounded-panel border border-line bg-surface lg:h-[calc(100dvh-11.5rem)] lg:min-h-[28rem]">
            @if (selection(); as s) {
              <header class="flex items-start gap-3 border-b border-line-soft p-4">
                <div class="min-w-0 flex-1">
                  <p class="text-meta font-medium uppercase tracking-wider text-muted">{{ kindLabel(s) }}</p>
                  <h2 class="truncate font-mono text-section">{{ titleOf(s) }}</h2>
                </div>
                <button corralButton="ghost" size="icon" type="button" [corralTooltip]="t().map.deselect" (click)="selected.set(null)">
                  <corral-icon name="close" />
                </button>
              </header>
              <div class="flex flex-1 flex-col gap-5 overflow-y-auto p-4">
                @switch (s.kind) {
                  @case ('instance') {
                    @let n = s.node;
                    <div class="flex flex-wrap items-center gap-2">
                      <corral-status-pill kind="instance" [status]="statusOf(n)" />
                      <corral-badge>{{ n.kind === 'VM' ? t().common.virtualMachine : t().common.container }}</corral-badge>
                      @if (n.copy) { <corral-badge>{{ t().common.temporaryCopy }}</corral-badge> }
                    </div>
                    @if (n.copy) {
                      <corral-alert tone="info">{{ t().map.copyNote }}</corral-alert>
                    }
                    @if (n.displaced) {
                      <corral-alert tone="warning">{{ t().map.displacedNote }}</corral-alert>
                    }
                    <dl class="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-small">
                      <dt class="text-muted">{{ t().common.node }}</dt>
                      <dd><button type="button" class="font-mono text-accent hover:underline" (click)="focus('member:' + n.member)">{{ n.member }}</button></dd>
                      <dt class="text-muted">{{ t().map.kindStack }}</dt>
                      <dd>
                        @if (n.stack) {
                          <button type="button" class="font-mono text-accent hover:underline" (click)="focus(n.group)">{{ n.stack }}</button>
                        } @else {
                          <span class="text-muted">{{ t().common.unmanaged }}</span>
                        }
                      </dd>
                      @if (n.service) {
                        <dt class="text-muted">{{ t().map.service }}</dt>
                        <dd class="font-mono">{{ n.service }}</dd>
                      }
                      <dt class="text-muted">{{ t().common.project }}</dt>
                      <dd class="font-mono">{{ n.project }}</dd>
                      <dt class="text-muted">{{ t().map.addresses }}</dt>
                      <dd class="flex flex-col font-mono">
                        @for (a of n.addresses; track a) { <span class="truncate">{{ a }}</span> } @empty { <span class="text-muted">—</span> }
                      </dd>
                      <dt class="text-muted">{{ t().map.networks }}</dt>
                      <dd class="font-mono">{{ n.networks.join(', ') || '—' }}</dd>
                    </dl>
                    <div class="flex flex-col gap-3">
                      <corral-usage-bar [label]="t().map.cpu" [share]="n.cpu" [detail]="percent(n.cpu)" />
                      <corral-usage-bar [label]="t().map.ram" [share]="n.memory" [detail]="n.memoryUnlimited ? t().map.noLimit : percent(n.memory)" />
                    </div>
                    @let links = linksOf(n);
                    @if (links.routes.length || links.uses.length || links.usedBy.length) {
                      @if (links.routes.length) {
                        <section class="flex flex-col gap-1.5">
                          <h3 class="text-meta font-medium uppercase tracking-wider text-muted">{{ t().map.routesIn }}</h3>
                          @for (r of links.routes; track r.host.id) {
                            <button type="button" class="flex flex-col items-start rounded-control px-2 py-1 text-left hover:bg-sunken" (click)="focus(r.host.id)">
                              <span class="font-mono text-small text-accent">{{ r.host.host }}</span>
                              <span class="text-meta" [class]="r.via ? 'text-muted' : 'text-danger'">{{ r.via ? t().map.through(r.via) : t().map.noIngress }}</span>
                            </button>
                          }
                        </section>
                      }
                      @for (list of [{ heading: t().map.refsOut, nodes: links.uses }, { heading: t().map.refsIn, nodes: links.usedBy }]; track list.heading) {
                        @if (list.nodes.length) {
                          <section class="flex flex-col gap-1.5">
                            <h3 class="text-meta font-medium uppercase tracking-wider text-muted">{{ list.heading }}</h3>
                            @for (o of list.nodes; track o.id) {
                              <button type="button" class="flex items-center gap-2 rounded-control px-2 py-1 text-left hover:bg-sunken" (click)="focus(o.id)">
                                <corral-status-pill kind="instance" [status]="statusOf(o)" />
                                <span class="truncate font-mono text-small">{{ o.name }}</span>
                              </button>
                            }
                          </section>
                        }
                      }
                    } @else {
                      <p class="text-small text-muted">{{ t().map.noLinks }}</p>
                    }
                    <div class="mt-auto flex flex-wrap gap-2 pt-2">
                      <button corralButton="primary" type="button" (click)="openNode(n)">{{ t().map.openInstance }}</button>
                      @if (n.stack) {
                        <button corralButton type="button" (click)="open(['/stacks', n.stack])">{{ t().map.openStack }}</button>
                      }
                    </div>
                  }
                  @case ('group') {
                    @let g = s.group;
                    @if (stackOf(g); as st) {
                      <div class="flex flex-wrap items-center gap-2">
                        <corral-status-pill kind="stack" [status]="st.status" />
                        @if (g.ingress) { <corral-badge tone="accent">{{ t().map.ingress }}</corral-badge> }
                      </div>
                      @if (g.displaced) { <corral-alert tone="warning">{{ t().map.displacedNote }}</corral-alert> }
                      @if (g.drift) { <corral-alert tone="info">{{ t().map.driftNote }}</corral-alert> }
                      <dl class="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-small">
                        <dt class="text-muted">{{ t().map.homeNode }}</dt>
                        <dd class="font-mono">{{ st.member ?? '—' }}</dd>
                        @if (g.displaced) {
                          <dt class="text-muted">{{ t().map.drawnOn }}</dt>
                          <dd class="font-mono">{{ g.member }}</dd>
                        }
                        <dt class="text-muted">{{ t().common.project }}</dt>
                        <dd class="font-mono">{{ st.project }}</dd>
                        <dt class="text-muted">{{ t().map.revisionLabel }}</dt>
                        <dd>{{ t().map.revision(st.applied_revision, st.latest_revision) }}</dd>
                      </dl>
                    } @else {
                      <p class="text-small text-muted">{{ t().map.unmanagedNote }}</p>
                    }
                    <section class="flex flex-col gap-1.5">
                      <h3 class="text-meta font-medium uppercase tracking-wider text-muted">{{ t().map.instances }} · {{ g.nodes.length }}</h3>
                      @for (o of nodesOf(g.nodes); track o.id) {
                        <button type="button" class="flex items-center gap-2 rounded-control px-2 py-1 text-left hover:bg-sunken" (click)="focus(o.id)">
                          <corral-status-pill kind="instance" [status]="statusOf(o)" />
                          <span class="truncate font-mono text-small">{{ o.name }}</span>
                        </button>
                      }
                    </section>
                    @if (g.stack) {
                      <div class="mt-auto flex flex-wrap gap-2 pt-2">
                        <button corralButton="primary" type="button" (click)="open(['/stacks', g.stack])">{{ t().map.openStack }}</button>
                      </div>
                    }
                  }
                  @case ('member') {
                    @let m = s.member;
                    @let row = nodeRow(m.name);
                    <div class="flex flex-wrap items-center gap-2">
                      <corral-status-pill kind="member" [status]="row?.status ?? 'unknown'" />
                      @if (row) { <span class="text-small text-muted">{{ t().map.running(row.running, row.instances) }}</span> }
                    </div>
                    <div class="flex flex-col gap-3">
                      <corral-usage-bar [label]="t().map.cpu" [share]="row?.cpuShare ?? null" [detail]="percent(row?.cpuShare)" />
                      <corral-usage-bar [label]="t().map.ram" [share]="row?.ramShare ?? null" [detail]="percent(row?.ramShare)" />
                      <corral-usage-bar [label]="t().map.disk" [share]="row?.diskShare ?? null" [detail]="percent(row?.diskShare)" />
                    </div>
                    <section class="flex flex-col gap-1.5">
                      <h3 class="text-meta font-medium uppercase tracking-wider text-muted">{{ t().map.stacks }}</h3>
                      @for (g of groupsOn(m.name); track g.id) {
                        <button type="button" class="flex items-center justify-between gap-2 rounded-control px-2 py-1 text-left hover:bg-sunken" (click)="focus(g.id)">
                          <span class="truncate text-small" [class]="g.stack ? 'font-mono text-ink' : 'text-muted'">{{ g.stack ?? g.label }}</span>
                          <span class="text-meta text-muted">{{ t().map.count(g.nodes.length) }}</span>
                        </button>
                      }
                    </section>
                    <div class="mt-auto flex flex-wrap gap-2 pt-2">
                      <button corralButton="primary" type="button" (click)="open(['/nodes', m.name])">{{ t().map.openNode }}</button>
                    </div>
                  }
                  @case ('host') {
                    @let h = s.host;
                    <dl class="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-small">
                      <dt class="text-muted">{{ t().map.url }}</dt>
                      <dd class="break-all font-mono">{{ h.url }}</dd>
                    </dl>
                    <section class="flex flex-col gap-1.5">
                      <h3 class="text-meta font-medium uppercase tracking-wider text-muted">{{ t().map.instances }}</h3>
                      @for (o of nodesOf(h.targets); track o.id) {
                        <button type="button" class="flex items-center gap-2 rounded-control px-2 py-1 text-left hover:bg-sunken" (click)="focus(o.id)">
                          <corral-status-pill kind="instance" [status]="statusOf(o)" />
                          <span class="truncate font-mono text-small">{{ o.name }}</span>
                        </button>
                      }
                    </section>
                    <div class="mt-auto flex flex-wrap gap-2 pt-2">
                      <a corralButton="primary" [href]="h.url" target="_blank" rel="noopener">{{ t().map.openUrl }}</a>
                    </div>
                  }
                }
              </div>
            } @else {
              <div class="flex flex-1 flex-col gap-5 overflow-y-auto p-4">
                <section class="flex flex-col gap-3">
                  <h2 class="text-section">{{ t().map.summary }}</h2>
                  <div class="grid grid-cols-2 gap-2">
                    @for (stat of stats(); track stat.label) {
                      <div class="rounded-card border border-line-soft bg-canvas px-3 py-2">
                        <p class="text-meta text-muted">{{ stat.label }}</p>
                        <p class="text-metric">{{ stat.value }}</p>
                      </div>
                    }
                  </div>
                  <p class="text-small text-muted">{{ t().map.hint }}</p>
                </section>

                <section class="flex flex-col gap-2">
                  <h3 class="text-meta font-medium uppercase tracking-wider text-muted">{{ t().map.legend }}</h3>
                  <ul class="flex flex-col gap-2 text-small">
                    <li class="flex items-center gap-3">
                      <svg viewBox="0 0 40 10" class="h-2.5 w-10 shrink-0" aria-hidden="true"><path d="M1,5 H39" class="stroke-accent" stroke-width="2" /></svg>
                      {{ t().map.legendRoute }}
                    </li>
                    <li class="flex items-center gap-3">
                      <svg viewBox="0 0 40 10" class="h-2.5 w-10 shrink-0" aria-hidden="true"><path d="M1,5 H39" class="stroke-ink-soft" stroke-width="2" stroke-dasharray="5 4" /></svg>
                      <span>{{ t().map.legendRef }} (<span class="font-mono">{{ refExample }}</span>), {{ t().map.legendRefNote }}</span>
                    </li>
                    <li class="flex items-center gap-3">
                      <svg viewBox="0 0 40 10" class="h-2.5 w-10 shrink-0" aria-hidden="true"><path d="M1,5 H39" class="stroke-danger" stroke-width="2" stroke-dasharray="5 4" /></svg>
                      {{ t().map.legendMissing }}
                    </li>
                    <li class="flex items-center gap-3">
                      <svg viewBox="0 0 40 10" class="h-2.5 w-10 shrink-0" aria-hidden="true">
                        <rect x="1" y="3.5" width="18" height="3" rx="1.5" class="fill-accent" /><rect x="21" y="3.5" width="18" height="3" rx="1.5" class="fill-sunken" /><rect x="21" y="3.5" width="7" height="3" rx="1.5" class="fill-accent" />
                      </svg>
                      {{ t().map.legendBars }}
                    </li>
                    <li class="flex items-center gap-3">
                      <span class="corral-no-data block h-1.5 w-10 shrink-0 rounded-full"></span>
                      {{ t().map.legendNoLimit }}
                    </li>
                    <li class="flex items-center gap-3">
                      <svg viewBox="0 0 40 14" class="h-3.5 w-10 shrink-0" aria-hidden="true"><rect x="1" y="1" width="38" height="12" rx="3" class="fill-surface stroke-unknown-border" stroke-dasharray="4 3" /></svg>
                      {{ t().common.noData }}
                    </li>
                    <li class="flex items-center gap-3">
                      <span class="w-10 shrink-0 text-center text-warning">⚠</span>
                      {{ t().map.legendDisplaced }}
                    </li>
                  </ul>
                </section>

                <section class="flex flex-col gap-2">
                  <h3 class="text-meta font-medium uppercase tracking-wider text-muted">{{ t().map.networks }}</h3>
                  @for (n of map.networks; track n.name) {
                    <div class="flex items-center justify-between gap-3 rounded-control px-2 py-1.5 hover:bg-accent-soft"
                         (mouseenter)="network.set(n.name)" (mouseleave)="network.set(null)">
                      <div class="min-w-0">
                        <p class="truncate font-mono text-small">{{ n.name }}</p>
                        <p class="truncate text-meta text-muted">{{ n.type ?? t().map.hostInterface }}@if (n.ipv4) { · <span class="font-mono">{{ n.ipv4 }}</span> }</p>
                      </div>
                      <span class="shrink-0 text-meta text-muted">{{ t().map.count(n.instances.length) }}</span>
                    </div>
                  } @empty {
                    <p class="text-small text-muted">{{ t().map.noNetworks }}</p>
                  }
                </section>
              </div>
            }
          </aside>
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
  protected readonly query = signal('');
  protected readonly hovered = signal<string | null>(null);
  protected readonly selected = signal<string | null>(null);
  protected readonly network = signal<string | null>(null);
  /** null: fit the whole map. */
  protected readonly view = signal<View | null>(null);
  protected readonly refExample = '${services.db.host}';
  protected readonly memberHeader = MEMBER_HEADER;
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
    const usage: Record<string, InstanceUsage> = {};
    for (const row of this.store.instanceRows()) {
      usage[row.key] = {
        cpu: row.cpuPercent == null ? null : row.cpuPercent / 100,
        memory: row.memoryUsed != null && row.memoryLimit ? row.memoryUsed / row.memoryLimit : null,
        unlimited: row.unlimitedMemory,
        addresses: row.addresses,
      };
    }
    return layoutMap({
      members: this.store.nodes().map((n) => ({ name: n.name, status: n.status, cpu: n.cpuShare, ram: n.ramShare })),
      instances: this.store.inventory()?.instances ?? [],
      stacks: this.store.stacks(),
      networks: this.store.inventory()?.networks ?? null,
      usage,
      filter: this.filter(),
    });
  });

  private readonly bounds = computed<View>(() => ({ x: 0, y: 0, w: this.layout().width, h: this.layout().height }));

  protected readonly viewBox = computed(() => {
    const v = this.view() ?? this.bounds();
    return `${v.x} ${v.y} ${v.w} ${v.h}`;
  });

  protected readonly projects = computed(() =>
    [...new Set((this.store.inventory()?.instances ?? []).map((i) => i.project))].sort());
  protected readonly memberNames = computed(() => this.store.nodes().map((n) => n.name).sort());

  protected readonly subtitle = computed(() => {
    const at = this.store.sampleAt() ?? this.store.loadedAt();
    return t().map.updated(formatWhen(at));
  });

  protected readonly stats = computed(() => {
    const map = this.layout();
    return [
      { label: t().map.members, value: map.members.length },
      { label: t().map.stacks, value: new Set(map.groups.filter((g) => g.stackId).map((g) => g.stackId)).size },
      { label: t().map.instances, value: map.nodes.length },
      { label: t().map.routes, value: map.hosts.length },
    ];
  });

  private readonly byId = computed(() => {
    const map = this.layout();
    const ids = new Map<string, InstanceNode | GroupBox | MemberBox | HostNode>();
    for (const item of [...map.members, ...map.groups, ...map.hosts, ...map.nodes]) {
      ids.set(item.id, item);
    }
    return ids;
  });

  /** The selection, as long as what was selected is still drawn. */
  protected readonly selection = computed<Selection | null>(() => {
    const id = this.selected();
    const item = id ? this.byId().get(id) : undefined;
    if (!id || !item) {
      return null;
    }
    if (id.startsWith('member:')) return { kind: 'member', member: item as MemberBox };
    if (id.startsWith('host:')) return { kind: 'host', host: item as HostNode };
    if (id.startsWith('stack:') || id.startsWith('none:')) return { kind: 'group', group: item as GroupBox };
    return { kind: 'instance', node: item as InstanceNode };
  });

  /** What the search finds: instances by name, service or stack, and hosts. */
  protected readonly matches = computed<Set<string>>(() => {
    const q = this.query().trim().toLowerCase();
    if (!q) {
      return new Set();
    }
    const map = this.layout();
    const found = new Set<string>();
    for (const n of map.nodes) {
      if ([n.name, n.service, n.stack].some((s) => s?.toLowerCase().includes(q))) found.add(n.id);
    }
    for (const h of map.hosts) {
      if (h.host.toLowerCase().includes(q)) found.add(h.id);
    }
    return found;
  });

  /** What is lit: a hovered network, item or the search, else the selection; null lights all. */
  private readonly lit = computed<Set<string> | null>(() => {
    const network = this.network();
    if (network) {
      return new Set(this.layout().networks.find((n) => n.name === network)?.instances ?? []);
    }
    const hovered = this.hovered();
    if (hovered) {
      return this.neighbourhood(hovered);
    }
    if (this.query().trim()) {
      return this.matches();
    }
    const selected = this.selection() ? this.selected() : null;
    return selected ? this.neighbourhood(selected) : null;
  });

  private neighbourhood(id: string): Set<string> {
    const item = this.byId().get(id);
    const lit = new Set([id]);
    if (!item) {
      return lit;
    }
    if ('nodes' in item) {
      item.nodes.forEach((n) => lit.add(n));
      return lit;
    }
    const map = this.layout();
    if ('targets' in item) {
      for (const target of item.targets) {
        lit.add(target);
        for (const e of map.edges) {
          if (e.to === target && e.kind === 'route') lit.add(e.from);
        }
      }
      return lit;
    }
    for (const e of map.edges) {
      if (e.from === id) lit.add(e.to);
      if (e.to === id) lit.add(e.from);
    }
    for (const h of map.hosts) {
      if (h.targets.includes(id)) lit.add(h.id);
    }
    return lit;
  }

  protected dimmed(id: string): boolean {
    const lit = this.lit();
    return !!lit && !lit.has(id);
  }

  /** A member or a group is dimmed when nothing lit is in it and it is not lit itself. */
  protected dimmedBox(nodes: readonly string[], id: string): boolean {
    const lit = this.lit();
    return !!lit && !lit.has(id) && !nodes.some((n) => lit.has(n));
  }

  protected litEdge(e: Edge): boolean {
    const lit = this.lit();
    return !!lit && lit.has(e.from) && lit.has(e.to);
  }

  protected dimmedEdge(e: Edge): boolean {
    return !!this.lit() && !this.litEdge(e);
  }

  protected isSelected(id: string): boolean {
    return this.selected() === id;
  }

  protected glyphOf(shape: Shape, tone: Tone, x: number, y: number): Glyph {
    return glyph(shape, tone, x, y);
  }

  protected globe(x: number, y: number): string {
    return `M${x - 6},${y}a6,6 0 1,0 12,0a6,6 0 1,0 -12,0M${x - 6},${y}h12M${x},${y - 6}c-3.2,3.6 -3.2,8.4 0,12c3.2,-3.6 3.2,-8.4 0,-12`;
  }

  protected percent(share: number | null | undefined): string {
    return formatPercent(share == null ? null : share * 100);
  }

  protected barWidth(share: number, width: number): number {
    return Math.max(share > 0 ? 2 : 0, Math.min(1, share) * width);
  }

  protected barClass(share: number): string {
    return BAR[usageLevel(share)];
  }

  protected memberBars(m: MemberBox) {
    const w = (m.w - 48) / 2;
    return [
      { label: t().map.cpu, share: m.cpu, x: m.x + 16, w },
      { label: t().map.ram, share: m.ram, x: m.x + 32 + w, w },
    ];
  }

  protected nodeBars(n: InstanceNode) {
    const w = (n.w - 27 - 12 - 8) / 2;
    return [
      { share: n.cpu, unlimited: false, x: n.x + 27, w },
      { share: n.memory, unlimited: n.memoryUnlimited, x: n.x + 27 + w + 8, w },
    ];
  }

  protected nodeClass(n: InstanceNode): string {
    if (this.isSelected(n.id)) return 'fill-surface stroke-accent';
    if (n.unknown) return 'fill-surface stroke-unknown-border';
    return this.hovered() === n.id ? 'fill-surface stroke-line-strong' : 'fill-surface stroke-line';
  }

  protected groupClass(g: GroupBox): string {
    const stroke = this.isSelected(g.id) ? 'stroke-accent' : g.ingress ? 'stroke-accent-border' : g.stack ? 'stroke-line' : 'stroke-line-strong';
    const fill = g.ingress ? 'fill-accent-soft' : g.stack ? 'fill-canvas' : 'fill-surface';
    return `${fill} ${stroke}`;
  }

  protected badgeOf(g: GroupBox): { label: string; w: number; box: string; text: string } | null {
    const [label, box, text] = g.displaced
      ? [t().map.displaced, 'fill-warning-bg stroke-warning-border', 'fill-warning text-meta font-medium']
      : g.drift
        ? [t().map.drift, 'fill-info-bg stroke-info-border', 'fill-info text-meta font-medium']
        : g.ingress
          ? [t().map.ingress, 'fill-surface stroke-accent-border', 'fill-accent text-meta font-medium']
          : [null, '', ''];
    return label ? { label, w: label.length * 6.4 + 16, box, text } : null;
  }

  protected edgeClass(e: Edge): string {
    const flow = e.kind === 'route' && !e.missing && this.litEdge(e) ? ' corral-flow' : '';
    return (e.missing ? 'stroke-danger' : e.kind === 'route' ? 'stroke-accent' : 'stroke-ink-soft') + flow;
  }

  // -- the side panel ---------------------------------------------------------------------------

  protected kindLabel(s: Selection): string {
    switch (s.kind) {
      case 'instance': return t().map.kindInstance;
      case 'group': return s.group.stack ? t().map.kindStack : t().map.kindUnmanaged;
      case 'member': return t().map.kindNode;
      case 'host': return t().map.kindRoute;
    }
  }

  protected titleOf(s: Selection): string {
    switch (s.kind) {
      case 'instance': return s.node.name;
      case 'group': return s.group.stack ?? s.group.member;
      case 'member': return s.member.name;
      case 'host': return s.host.host;
    }
  }

  protected statusOf(n: InstanceNode): string {
    return this.store.inventory()?.instances?.find((i) => i.project === n.project && i.name === n.name)?.status ?? 'unknown';
  }

  protected stackOf(g: GroupBox) {
    return g.stackId ? this.store.stacks().find((s) => s.id === g.stackId) ?? null : null;
  }

  protected nodeRow(name: string) {
    return this.store.nodes().find((n) => n.name === name) ?? null;
  }

  protected nodesOf(ids: readonly string[]): InstanceNode[] {
    const byId = this.byId();
    return ids.map((id) => byId.get(id)).filter((n): n is InstanceNode => !!n && 'kind' in n);
  }

  protected groupsOn(member: string): GroupBox[] {
    return this.layout().groups.filter((g) => g.member === member);
  }

  protected linksOf(n: InstanceNode) {
    const map = this.layout();
    const ingressOf = (host: HostNode) =>
      map.edges.find((e) => e.from === host.id && !e.missing && map.edges.some((f) => f.from === e.to && f.to === n.id))?.to ?? null;
    const routes = map.hosts.filter((h) => h.targets.includes(n.id)).map((host) => {
      const via = ingressOf(host);
      return { host, via: via ? (this.byId().get(via) as InstanceNode | undefined)?.name ?? null : null };
    });
    const refs = map.edges.filter((e) => e.kind === 'ref');
    return {
      routes,
      uses: this.nodesOf(refs.filter((e) => e.from === n.id).map((e) => e.to)),
      usedBy: this.nodesOf(refs.filter((e) => e.to === n.id).map((e) => e.from)),
    };
  }

  // -- selection and navigation -----------------------------------------------------------------

  protected select(id: string, event?: Event): void {
    event?.stopPropagation();
    if (!this.dragged) {
      this.selected.set(this.selected() === id ? null : id);
    }
  }

  protected clear(): void {
    if (!this.dragged) {
      this.selected.set(null);
    }
  }

  /** Select an item from the panel or the search and bring it into view. */
  protected focus(id: string): void {
    const item = this.byId().get(id);
    if (!item) {
      return;
    }
    this.selected.set(id);
    this.centreOn(item);
  }

  protected findFirst(): void {
    const map = this.layout();
    const first = [...map.nodes, ...map.hosts].find((item) => this.matches().has(item.id));
    if (first) {
      this.query.set('');
      this.focus(first.id);
    }
  }

  protected filterBy(target: WritableSignal<string | null>, value: string): void {
    target.set(value || null);
    this.view.set(null);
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
    return this.view() ?? this.bounds();
  }

  private centreOn(box: Box): void {
    const v = this.current();
    const scale = Math.min(1, FOCUS_WIDTH / v.w);
    const w = v.w * scale;
    const h = v.h * scale;
    this.view.set({ x: box.x + box.w / 2 - w / 2, y: box.y + box.h / 2 - h / 2, w, h });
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
    const w = Math.min(Math.max(v.w * factor, 160), this.layout().width * 4);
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
