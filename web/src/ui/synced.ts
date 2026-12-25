import { useLayoutEffect, useRef } from "react";

// An uncontrolled field: React never writes it while the user types, only a
// redraw which brings another value does. That leaves caret and input method be.
export function useSynced<E extends HTMLElement, K extends keyof E>(property: K, value: E[K]) {
  const ref = useRef<E>(null);
  useLayoutEffect(() => {
    const element = ref.current;
    if (element && element[property] !== value) element[property] = value;
  });
  return ref;
}
