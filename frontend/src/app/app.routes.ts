import { Routes } from '@angular/router';

import { guestGuard, signedInGuard } from './core/guards';
import { LayoutComponent } from './layout/layout.component';

/** Each `title` names a page in core/i18n/messages/shell.ts (`titles`); TitleStrategy writes it. */
export const routes: Routes = [
  {
    path: 'login',
    canActivate: [guestGuard],
    title: 'login',
    loadComponent: () => import('./features/login/login.page').then((m) => m.LoginPage),
  },
  {
    path: '',
    component: LayoutComponent,
    canActivate: [signedInGuard],
    children: [
      {
        path: '',
        title: 'dashboard',
        loadComponent: () => import('./features/dashboard/dashboard.page').then((m) => m.DashboardPage),
      },
      {
        path: 'map',
        title: 'map',
        loadComponent: () => import('./features/map/map.page').then((m) => m.MapPage),
      },
      {
        path: 'instances',
        title: 'instances',
        loadComponent: () => import('./features/instances/list.page').then((m) => m.InstanceListPage),
      },
      {
        path: 'instances/new',
        title: 'newInstance',
        loadComponent: () => import('./features/instances/new.page').then((m) => m.NewInstancePage),
      },
      {
        path: 'instances/:project/:name',
        title: 'instance',
        loadComponent: () => import('./features/instances/instance.page').then((m) => m.InstancePage),
      },
      {
        path: 'nodes',
        title: 'nodes',
        loadComponent: () => import('./features/nodes/nodes.page').then((m) => m.NodesPage),
      },
      {
        path: 'nodes/:name',
        title: 'node',
        loadComponent: () => import('./features/nodes/node.page').then((m) => m.NodePage),
      },
      {
        path: 'storage',
        title: 'storage',
        loadComponent: () => import('./features/storage/storage.page').then((m) => m.StoragePage),
      },
      {
        path: 'backups',
        title: 'backups',
        loadComponent: () => import('./features/backups/backups.page').then((m) => m.BackupsPage),
      },
      {
        path: 'backups/:id/restore',
        title: 'restore',
        loadComponent: () => import('./features/backups/restore.page').then((m) => m.RestorePage),
      },
      {
        path: 'images',
        title: 'images',
        loadComponent: () => import('./features/images/images.page').then((m) => m.ImagesPage),
      },
      {
        path: 'activity',
        title: 'activity',
        loadComponent: () => import('./features/activity/activity.page').then((m) => m.ActivityPage),
      },
      {
        path: 'stacks',
        title: 'stacks',
        loadComponent: () => import('./features/stacks/list.page').then((m) => m.StackListPage),
      },
      {
        path: 'stacks/new',
        title: 'newStack',
        loadComponent: () => import('./features/stacks/editor.page').then((m) => m.StackEditorPage),
      },
      {
        path: 'stacks/:name',
        title: 'stack',
        loadComponent: () => import('./features/stacks/detail.page').then((m) => m.StackDetailPage),
      },
      {
        path: 'stacks/:name/edit',
        title: 'editStack',
        loadComponent: () => import('./features/stacks/editor.page').then((m) => m.StackEditorPage),
      },
      {
        path: 'plans/:id',
        title: 'plan',
        loadComponent: () => import('./features/plans/plan.page').then((m) => m.PlanPage),
      },
      {
        path: 'operations/:id',
        title: 'operation',
        loadComponent: () => import('./features/operations/operation.page').then((m) => m.OperationPage),
      },
      {
        path: 'settings',
        title: 'settings',
        loadComponent: () => import('./features/settings/settings.page').then((m) => m.SettingsPage),
      },
      // Older addresses of the same views.
      { path: 'inventory', redirectTo: 'instances' },
      { path: 'monitor', redirectTo: '' },
    ],
  },
  { path: '**', redirectTo: '' },
];
