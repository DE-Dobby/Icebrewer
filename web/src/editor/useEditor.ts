import { useSyncExternalStore } from "react";
import { getVersion, state, subscribe } from "../core/store";

/** The state, and a redraw of the component after every change. The objects in it change in place. */
export function useEditor() {
  useSyncExternalStore(subscribe, getVersion);
  return state;
}
