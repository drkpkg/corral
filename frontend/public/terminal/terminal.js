// A shell in an instance (ADR 0015), through corral's API: keystrokes go out as binary frames,
// a resize as a JSON text frame, and the shell's output comes back as binary frames.
(() => {
  'use strict';
  const params = new URLSearchParams(location.search);
  const project = params.get('project') || 'default';
  const name = params.get('name') || '';
  const status = document.getElementById('status');
  // The panel's language (src/app/core/i18n, STORAGE_KEY), or the browser's.
  let lang = 'es';
  try {
    lang = localStorage.getItem('corral.lang') || (navigator.language.toLowerCase().startsWith('es') ? 'es' : 'en');
  } catch {
    lang = navigator.language.toLowerCase().startsWith('es') ? 'es' : 'en';
  }
  document.documentElement.lang = lang;
  const T = {
    es: {
      connecting: 'conectando…',
      connected: 'conectado',
      disconnected: (why) => `desconectado: ${why}`,
      reasons: {
        1000: 'la shell terminó',
        4401: 'la sesión caducó: entra de nuevo en el panel',
        4403: 'sin permiso: la terminal necesita el rol admin',
        4409: 'la instancia no está en ejecución',
        4502: 'no se pudo iniciar la shell',
      },
    },
    en: {
      connecting: 'connecting…',
      connected: 'connected',
      disconnected: (why) => `disconnected: ${why}`,
      reasons: {
        1000: 'the shell ended',
        4401: 'the session expired: sign in to the panel again',
        4403: 'not allowed: the terminal needs the admin role',
        4409: 'the instance is not running',
        4502: 'the shell could not start',
      },
    },
  }[lang === 'es' ? 'es' : 'en'];
  status.textContent = T.connecting;
  document.getElementById('title').textContent = `${project}/${name}`;
  document.title = `${name} · terminal · corral`;

  const term = new Terminal({
    cursorBlink: true,
    fontFamily: 'ui-monospace, "IBM Plex Mono", "SFMono-Regular", monospace',
    fontSize: 14,
    theme: { background: '#1b2430', foreground: '#e6eef6', cursor: '#e6eef6' },
  });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(document.getElementById('screen'));
  fit.fit();
  term.focus();

  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  const path = `/api/v1/instances/${encodeURIComponent(project)}/${encodeURIComponent(name)}`;
  const ws = new WebSocket(`${scheme}://${location.host}${path}/terminal?cols=${term.cols}&rows=${term.rows}`);
  ws.binaryType = 'arraybuffer';
  const encoder = new TextEncoder();

  ws.onopen = () => {
    status.textContent = T.connected;
  };
  ws.onmessage = (event) => {
    term.write(typeof event.data === 'string' ? event.data : new Uint8Array(event.data));
  };
  ws.onclose = (event) => {
    status.textContent = T.disconnected(T.reasons[event.code] || event.reason || T.reasons[1000]);
    status.classList.add('ended');
    term.options.disableStdin = true;
  };
  term.onData((data) => {
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(encoder.encode(data));
    }
  });
  term.onResize(({ cols, rows }) => {
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ cols, rows }));
    }
  });
  window.addEventListener('resize', () => fit.fit());
})();
