// What the Local network modal asks of the server (GET and the Mark as known / Forget calls under /api/devices/{id}/clients).
// Nothing here touches the page; a refused answer throws an ApiError ("HTTP <status>").

import { getJson, request } from '../../js/api.js';
import { deviceUrl } from './clients-view.js';

export const fetchClients = () => getJson(`${deviceUrl()}/clients`);

// The counts between two times (seconds); the router's retention bounds how far back the server has any.
export const fetchClientsHistory = (from, to) => getJson(`${deviceUrl()}/clients/history?start_time=${from}&end_time=${to}`);

// Mark as known (POST, with the name) or Forget (DELETE). A refusal throws an Error whose message is the server's own
// words when it sent a string, else "HTTP <status>".
export async function sendKnown(key, method, body) {
  const res = await request(`${deviceUrl()}/clients/${encodeURIComponent(key)}/known`, { method, ...(body ? { json: body } : {}), parse: false });
  if (!res.ok) throw new Error(typeof res.detail === 'string' ? res.detail : `HTTP ${res.status}`);
}
