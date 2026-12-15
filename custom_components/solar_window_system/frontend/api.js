// Transport + polling for the Solar Window System panel.
//
// The transport mirrors the Home Assistant websocket promise shape:
// transport(msg) -> Promise<result>. In the real panel this is
// hass.connection.sendMessagePromise; in tests and in the mock harness
// it is a plain function returning fixture payloads.

export const GET_STATE_TYPE = "solar_window_system/get_state";
export const DEFAULT_POLL_INTERVAL_MS = 5000;

/**
 * Create the panel API over a websocket-like transport.
 * getState(entryId) sends { type: "solar_window_system/get_state",
 * entry_id } and resolves with the backend result payload.
 */
export function createApi(transport) {
  if (typeof transport !== "function") {
    throw new TypeError("createApi requires a transport function");
  }
  let pollTimer = null;
  let pollInFlight = false;

  function getState(entryId) {
    const msg = { type: GET_STATE_TYPE, entry_id: entryId };
    // Defer through a promise so a synchronously throwing transport
    // surfaces as a rejection the caller can handle uniformly.
    return Promise.resolve().then(() => transport(msg));
  }

  /**
   * Poll getState every intervalMs (default 5s) while started.
   * Fetches immediately, skips ticks while a fetch is in flight, and
   * reports failures via options.onError without stopping the poll.
   * Returns a stop function; api.stopPolling() does the same.
   */
  function startPolling(entryId, onState, options = {}) {
    stopPolling();
    const intervalMs = options.intervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    const onError = options.onError;
    const tick = () => {
      if (pollInFlight) {
        return;
      }
      pollInFlight = true;
      getState(entryId)
        .then((state) => {
          onState(state);
        })
        .catch((err) => {
          if (typeof onError === "function") {
            onError(err);
          }
        })
        .finally(() => {
          pollInFlight = false;
        });
    };
    tick();
    pollTimer = setInterval(tick, intervalMs);
    return stopPolling;
  }

  function stopPolling() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    pollInFlight = false;
  }

  return { getState, startPolling, stopPolling };
}
