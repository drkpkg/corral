/** The shared components (shared/ui, shared/warnings.component.ts). */
export const es = {
  required: 'obligatorio',
  pager: {
    range: (first: number, last: number, total: number) => `${first}–${last} de ${total}`,
    previous: 'Página anterior',
    next: 'Página siguiente',
    pages: 'Páginas',
  },
  closeToast: 'Cerrar aviso',
  capacityUnknown: (reason: string) => `Desconocido: ${reason || 'no se pudo leer'}`,
  net: {
    received: 'recibido',
    sent: 'enviado',
    peak: 'pico',
    lastMinutes: (n: number) => `últimos ${n} min`,
    lastSeconds: (n: number) => `últimos ${n} s`,
    summary: (label: string, rx: string, tx: string, peakRx: string, peakTx: string) =>
      `${label}: recibido ${rx}, enviado ${tx}; pico recibido ${peakRx}, pico enviado ${peakTx}`,
  },
  warnings: {
    high: 'Alta',
    moderate: 'Media',
    low: 'Baja',
    times: (n: number) => (n === 1 ? '1 vez' : `${n} veces`),
    seen: 'vista',
    markSeen: 'Marcar como vista',
    pages: 'Páginas de avisos',
  },
};

export const en: typeof es = {
  required: 'required',
  pager: {
    range: (first, last, total) => `${first}–${last} of ${total}`,
    previous: 'Previous page',
    next: 'Next page',
    pages: 'Pages',
  },
  closeToast: 'Close notice',
  capacityUnknown: (reason) => `Unknown: ${reason || 'could not be read'}`,
  net: {
    received: 'received',
    sent: 'sent',
    peak: 'peak',
    lastMinutes: (n) => `last ${n} min`,
    lastSeconds: (n) => `last ${n} s`,
    summary: (label, rx, tx, peakRx, peakTx) =>
      `${label}: received ${rx}, sent ${tx}; peak received ${peakRx}, peak sent ${peakTx}`,
  },
  warnings: {
    high: 'High',
    moderate: 'Moderate',
    low: 'Low',
    times: (n) => (n === 1 ? 'once' : `${n} times`),
    seen: 'seen',
    markSeen: 'Mark as seen',
    pages: 'Warning pages',
  },
};
