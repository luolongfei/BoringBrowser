// SPDX-License-Identifier: GPL-3.0-only
import { computed, shallowReactive } from "vue";

const prefix = "bb.control.";
const tickets = shallowReactive(new Map<string, string>());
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
  if (value) tickets.set(key, value);
});

export function clearControlTickets() {
  session.abort();
  session = new AbortController();
  tickets.clear();
  storedTickets((key) => sessionStorage.removeItem(key));
}

export function useControlTicket(instanceId: string) {
  const key = prefix + instanceId;
  const { signal } = session;
  const token = computed({
    get: () => (signal.aborted ? "" : (tickets.get(key) ?? "")),
    set(value: string) {
      // A late request from a previous login cannot overwrite the current lease.
      if (signal.aborted) return;
      if (value) tickets.set(key, value);
      else tickets.delete(key);
      try {
        if (value) sessionStorage.setItem(key, value);
        else sessionStorage.removeItem(key);
      } catch {
        // Keep the in-memory value if persistence is blocked or full.
      }
    },
  });
  return { token, signal };
}
