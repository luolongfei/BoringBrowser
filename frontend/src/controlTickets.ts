// SPDX-License-Identifier: GPL-3.0-only
import { computed, shallowReactive } from "vue";

const prefix = "bb.control.";
export type ControlGrant = { ticket: string; reconnectSeconds?: number };
const tickets = shallowReactive(new Map<string, ControlGrant>());
const requests = shallowReactive(new Set<string>());
let session = new AbortController();

function storedTickets(visit: (key: string) => void) {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(prefix)) visit(key);
    }
  } catch {
    // Storage may be unavailable. In-memory tickets still survive closing the viewer.
  }
}

// Restore once per page. A failed storage removal must not restore an old ticket
// when this page opens another viewer after logout.
storedTickets((key) => {
  const value = sessionStorage.getItem(key);
  if (value) tickets.set(key, { ticket: value });
});

export function clearControlTickets() {
  session.abort();
  session = new AbortController();
  requests.clear();
  tickets.clear();
  storedTickets((key) => sessionStorage.removeItem(key));
}

export function useControlTicket(instanceId: string) {
  const key = prefix + instanceId;
  const { signal } = session;
  const grant = computed(() => (signal.aborted ? undefined : tickets.get(key)));
  const token = computed(() => grant.value?.ticket ?? "");
  const reconnectSeconds = computed(() => grant.value?.reconnectSeconds);
  const requesting = computed(() => !signal.aborted && requests.has(key));
  function store(value?: ControlGrant) {
    if (value) tickets.set(key, value);
    else tickets.delete(key);
    try {
      if (value) sessionStorage.setItem(key, value.ticket);
      else sessionStorage.removeItem(key);
    } catch {
      // Keep the in-memory value if persistence is blocked or full.
    }
  }
  // A request can finish after the drawer is closed and reopened.
  async function request(read: () => Promise<ControlGrant>) {
    if (signal.aborted || token.value || requesting.value) return;
    requests.add(key);
    try {
      const data = await read();
      if (signal.aborted) return;
      store(data);
      return data;
    } finally {
      if (!signal.aborted) requests.delete(key);
    }
  }
  function clear(expected: string) {
    if (!signal.aborted && expected && token.value === expected) store();
  }
  function renew(seconds?: number) {
    if (!signal.aborted && token.value && reconnectSeconds.value !== seconds)
      tickets.set(key, { ticket: token.value, reconnectSeconds: seconds });
  }
  return { token, signal, reconnectSeconds, requesting, request, clear, renew };
}
