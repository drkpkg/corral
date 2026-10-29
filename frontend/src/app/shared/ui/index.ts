/**
 * The panel's UI primitives (lifted from OSaaS, ADR 0003). Import from here. Every one is built
 * on the tokens in styles.css: a component in features/ should not need to name a colour.
 */
export { AlertComponent } from './alert.component';
export type { AlertTone } from './alert.component';
export { BadgeComponent } from './badge.component';
export type { BadgeTone } from './badge.component';
export { ButtonDirective } from './button.directive';
export { CapacityBarComponent } from './capacity-bar.component';
export { CardComponent } from './card.component';
export { DialogComponent } from './dialog.component';
export { MetricCardComponent } from './metric-card.component';
export { NetChartComponent } from './net-chart.component';
export type { MetricState } from './metric-card.component';
export { TabsComponent } from './tabs.component';
export type { TabItem } from './tabs.component';
export { ToastService, ToastsComponent } from './toast';
export { UsageBarComponent } from './usage-bar.component';
export { ControlDirective } from './control.directive';
export { EmptyStateComponent } from './empty-state.component';
export { FieldComponent } from './field.component';
export { FormActionsDirective } from './form-actions.directive';
export { ICONS, IconComponent } from './icon.component';
export { LanguageSwitchComponent } from './language-switch.component';
export { LogoComponent } from './logo.component';
export type { IconName } from './icon.component';
export { PAGE_SIZE, PagerComponent, Pages } from './pager.component';
export { TooltipDirective } from './tooltip.directive';
export { PageHeaderComponent } from './page-header.component';
export { SparklineComponent } from './sparkline.component';
export { StatusPillComponent, present } from './status-pill.component';
export { TipComponent } from './tip.component';
export {
  TableCellDirective,
  TableDirective,
  TableHeaderCellDirective,
  TableRowDirective,
} from './table.directive';

import { AlertComponent } from './alert.component';
import { BadgeComponent } from './badge.component';
import { ButtonDirective } from './button.directive';
import { CapacityBarComponent } from './capacity-bar.component';
import { CardComponent } from './card.component';
import { DialogComponent } from './dialog.component';
import { MetricCardComponent } from './metric-card.component';
import { NetChartComponent } from './net-chart.component';
import { TabsComponent } from './tabs.component';
import { UsageBarComponent } from './usage-bar.component';
import { ControlDirective } from './control.directive';
import { EmptyStateComponent } from './empty-state.component';
import { FieldComponent } from './field.component';
import { FormActionsDirective } from './form-actions.directive';
import { IconComponent } from './icon.component';
import { LanguageSwitchComponent } from './language-switch.component';
import { LogoComponent } from './logo.component';
import { PagerComponent } from './pager.component';
import { TooltipDirective } from './tooltip.directive';
import { PageHeaderComponent } from './page-header.component';
import { SparklineComponent } from './sparkline.component';
import { StatusPillComponent } from './status-pill.component';
import { TipComponent } from './tip.component';
import {
  TableCellDirective,
  TableDirective,
  TableHeaderCellDirective,
  TableRowDirective,
} from './table.directive';

/** Spread into a component's `imports` to get the whole kit. */
export const CORRAL_UI = [
  AlertComponent,
  BadgeComponent,
  ButtonDirective,
  CapacityBarComponent,
  CardComponent,
  ControlDirective,
  DialogComponent,
  MetricCardComponent,
  NetChartComponent,
  TabsComponent,
  UsageBarComponent,
  EmptyStateComponent,
  FieldComponent,
  FormActionsDirective,
  IconComponent,
  LanguageSwitchComponent,
  LogoComponent,
  PagerComponent,
  TooltipDirective,
  PageHeaderComponent,
  SparklineComponent,
  StatusPillComponent,
  TipComponent,
  TableDirective,
  TableHeaderCellDirective,
  TableCellDirective,
  TableRowDirective,
] as const;
