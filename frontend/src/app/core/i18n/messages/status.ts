/** One label per technical state (shared/ui/status-pill.component.ts, docs/design.md). */
export const es = {
  instance: {
    running: 'En ejecución', stopped: 'Detenida', frozen: 'Congelada', starting: 'Iniciando…',
    stopping: 'Deteniendo…', freezing: 'Congelando…', thawed: 'En ejecución', migrating: 'Migrando…',
    restarting: 'Reiniciando…', error: 'Error', unknown: 'Sin datos',
  },
  member: { online: 'En línea', evacuated: 'Evacuado', degraded: 'Degradado', offline: 'Sin conexión', unknown: 'Sin datos' },
  stack: {
    new: 'Nuevo', applying: 'Aplicando…', active: 'Activo', failed: 'Falló', unknown: 'Desconocido',
    deleting: 'Borrando…', deleted: 'Borrado', restoring: 'Restaurando…',
  },
  operation: { pending: 'En cola', running: 'En curso', completed: 'Completada', failed: 'Fallida', unknown: 'Desconocida' },
  step: { pending: 'Pendiente', running: 'En curso', succeeded: 'Hecho', failed: 'Falló', unknown: 'Desconocido', skipped: 'Omitido' },
  plan: { ready: 'Por aplicar', applied: 'Aplicado', stale: 'Caducado' },
  backup: { running: 'En curso', stored: 'Guardada', readable: 'Legible', failed: 'Fallida', unknown: 'Desconocida' },
  restore: { running: 'En curso', completed: 'Completada', failed: 'Fallida', unknown: 'Desconocida' },
};

export const en: typeof es = {
  instance: {
    running: 'Running', stopped: 'Stopped', frozen: 'Frozen', starting: 'Starting…',
    stopping: 'Stopping…', freezing: 'Freezing…', thawed: 'Running', migrating: 'Migrating…',
    restarting: 'Restarting…', error: 'Error', unknown: 'No data',
  },
  member: { online: 'Online', evacuated: 'Evacuated', degraded: 'Degraded', offline: 'Offline', unknown: 'No data' },
  stack: {
    new: 'New', applying: 'Applying…', active: 'Active', failed: 'Failed', unknown: 'Unknown',
    deleting: 'Deleting…', deleted: 'Deleted', restoring: 'Restoring…',
  },
  operation: { pending: 'Queued', running: 'Running', completed: 'Completed', failed: 'Failed', unknown: 'Unknown' },
  step: { pending: 'Pending', running: 'Running', succeeded: 'Done', failed: 'Failed', unknown: 'Unknown', skipped: 'Skipped' },
  plan: { ready: 'Ready to apply', applied: 'Applied', stale: 'Stale' },
  backup: { running: 'Running', stored: 'Stored', readable: 'Readable', failed: 'Failed', unknown: 'Unknown' },
  restore: { running: 'Running', completed: 'Completed', failed: 'Failed', unknown: 'Unknown' },
};
