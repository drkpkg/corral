// A VM's screen (ADR 0015) through corral's API: spice-html5 opens one websocket per SPICE
// channel to the same URL, and corral relays each into the VM's one console (console.py).
import { SpiceMainConn, handle_resize, resize_helper, sendCtrlAltDel } from './spice/main.js';

const params = new URLSearchParams(location.search);
const project = params.get('project') || 'default';
const name = params.get('name') || '';
const status = document.getElementById('status');
const cad = document.getElementById('cad');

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
    screen: 'pantalla',
    connecting: 'conectando…',
    connected: 'conectado',
    disconnected: (why) => `desconectado: ${why}`,
    closed: 'la conexión se cerró',
    cad: 'Ctrl+Alt+Supr',
  },
  en: {
    screen: 'screen',
    connecting: 'connecting…',
    connected: 'connected',
    disconnected: (why) => `disconnected: ${why}`,
    closed: 'the connection closed',
    cad: 'Ctrl+Alt+Del',
  },
}[lang === 'es' ? 'es' : 'en'];
status.textContent = T.connecting;
cad.textContent = T.cad;
document.getElementById('title').textContent = `${project}/${name}`;
document.title = `${name} · ${T.screen} · corral`;

const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
const path = `/api/v1/instances/${encodeURIComponent(project)}/${encodeURIComponent(name)}/vga`;

function ended(text) {
  status.textContent = T.disconnected(text);
  status.classList.add('ended');
  cad.disabled = true;
}

try {
  const spice = new SpiceMainConn({
    uri: `${scheme}://${location.host}${path}`,
    screen_id: 'screen',
    onsuccess: () => {
      status.textContent = T.connected;
      cad.disabled = false;
    },
    onagent: () => {
      // The guest's agent resizes its display to this window (spice-vdagent in the VM).
      window.spice_connection = spice;
      resize_helper(spice);
      window.addEventListener('resize', handle_resize);
    },
    onerror: (error) => {
      ended(error && error.message ? error.message : T.closed);
      spice.stop();
    },
  });
  cad.addEventListener('click', () => sendCtrlAltDel(spice));
} catch (error) {
  ended(error.message);
}
