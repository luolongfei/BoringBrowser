// SPDX-License-Identifier: GPL-3.0-only
import { computed, shallowReactive } from "vue";

const prefix = "bb.control.";
export type ControlGrant = { ticket: string; reconnectSeconds?: number };
const tickets = shallowReactive(
  new Map<string, ControlGrant & { issued: number }>(),
);
const requests = shallowReactive(new Map<string, number>());
let sequence = 0;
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
  if (value) tickets.set(key, { ticket: value, issued: 0 });
});

function forget(key: string) {
  tickets.delete(key);
  try {
    sessionStorage.removeItem(key);
  } catch {
    // Storage can be unavailable even after a successful write.
  }
}

// Only a complete driver snapshot can retire tickets. Nothing is copied or
// scanned for unchanged revisions. A later claim or grant wins over this read.
export function beginControlSync() {
  if (!tickets.size && !requests.size) return;
  const before = sequence;
  return (active: Set<string>) => {
    for (const [key, attempt] of requests)
      if (attempt <= before && !active.has(key.slice(prefix.length)))
        requests.delete(key);
    for (const [key, grant] of tickets)
      if (grant.issued <= before && !active.has(key.slice(prefix.length)))
        forget(key);
  };
}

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
  function store(value: ControlGrant) {
    tickets.set(key, { ...value, issued: ++sequence });
    try {
      sessionStorage.setItem(key, value.ticket);
    } catch {
      // Keep the in-memory value if persistence is blocked or full.
    }
  }
  // A request can finish after the drawer is closed and reopened.
  async function request(read: () => Promise<ControlGrant>) {
    if (signal.aborted || token.value || requesting.value) return;
    const attempt = ++sequence;
    requests.set(key, attempt);
    try {
      const data = await read();
      if (signal.aborted || requests.get(key) !== attempt) return;
      store(data);
      return data;
    } finally {
      if (requests.get(key) === attempt) requests.delete(key);
    }
  }
  function clear(expected: string) {
    if (!signal.aborted && expected && token.value === expected) forget(key);
  }
  function renew(seconds?: number) {
    if (grant.value && reconnectSeconds.value !== seconds)
      tickets.set(key, { ...grant.value, reconnectSeconds: seconds });
  }
  return { token, signal, reconnectSeconds, requesting, request, clear, renew };
}
