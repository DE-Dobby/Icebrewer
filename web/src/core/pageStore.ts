import { useSyncExternalStore } from "react";
import { flushSync } from "react-dom";

/** A page's state. A change is on screen when set() returns, so that the code
 * after it can move the focus to what it has just shown. */
export function createStore<State extends object>(initial: State) {
  let state = initial;
  const listeners = new Set<() => void>();
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  };
  return {
    subscribe,
    get: () => state,
    set(patch: Partial<State>) {
      state = { ...state, ...patch };
      flushSync(() => listeners.forEach(listener => listener()));
    },
    use: () => useSyncExternalStore(subscribe, () => state),
  };
}
