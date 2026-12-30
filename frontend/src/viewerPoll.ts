// SPDX-License-Identifier: GPL-3.0-only
export function heartbeatDelay(seconds?: number) {
  // Leave time for a retry. Older drivers did not advertise a deadline.
  return seconds && seconds > 0
    ? Math.min(3000, Math.max(1, Math.floor((seconds * 1000) / 3)))
    : 3000;
}

// Frames and heartbeats each own one request and one timer. A response may
// already be queued when abort() runs, so also check the request's identity.
export function viewerPoll<T>(
  read: (controller: AbortController) => Promise<T>,
  accept: (value: T) => void,
  failed: (error: unknown) => void,
  interval: () => number | undefined,
) {
  let pending: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  function stop() {
    clearTimeout(timer);
    pending?.abort();
    pending = undefined;
  }
  function schedule(delay?: number) {
    clearTimeout(timer);
    const period = interval();
    if (!pending && period !== undefined)
      timer = setTimeout(start, delay ?? period);
  }
  async function start() {
    stop();
    if (interval() === undefined) return;
    const request = new AbortController();
    pending = request;
    try {
      const value = await read(request);
      if (pending === request) accept(value);
    } catch (error) {
      if (pending === request) failed(error);
    } finally {
      if (pending === request) {
        pending = undefined;
        schedule();
      }
    }
  }
  return { start, stop, schedule };
}
