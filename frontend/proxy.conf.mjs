// `npm start`: the dev server on :4200, with /api sent to a running corral.
//
//   CORRAL_DEV_API=https://192.0.2.10:17443 npm start
//
// The backend checks that a sign-in and every write come from its own origin (ADR 0011), so the
// proxy presents the backend's origin. The session cookie is HttpOnly and Secure; browsers keep
// a Secure cookie on http://localhost.
//
// CORRAL_DEV_TOKEN_FILE names a file holding a machine token (POST /api/v1/auth/tokens, short
// expiry): the proxy then adds it to every API call, so the panel's pages can be exercised
// without typing a password into a page whose requests go to another host. Development only:
// this file is never part of the build.
import { readFileSync } from 'node:fs';

const target = process.env.CORRAL_DEV_API || 'https://127.0.0.1:7443';
const tokenFile = process.env.CORRAL_DEV_TOKEN_FILE;
const headers = { Origin: target };
if (tokenFile) {
  headers.Authorization = `Bearer ${readFileSync(tokenFile, 'utf8').trim()}`;
}

// With corral down the dev server would answer 500 with no body. A proxy in front of corral
// answers 502, which the panel reads as "no connection" (src/app/core/api-error.ts).
function configure(proxy) {
  proxy.on('error', (_error, _request, response) => {
    if (typeof response?.writeHead === 'function' && !response.headersSent) {
      response.writeHead(502, { 'Content-Type': 'text/plain' });
      response.end('corral did not answer');
    }
  });
}

export default {
  '/api': { target, secure: false, changeOrigin: true, ws: true, headers, configure },
};
