import { useRef, useState } from "react";
import { Refused } from "./api.ts";
import { t } from "../core/i18n.ts";

/**
 * One action of the user at a time: a second click while it runs does nothing.
 * A lost answer says so, as nobody knows then whether it was done: `after` looks again.
 */
export function useAction(after: () => unknown) {
  const running = useRef(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  async function act(name: string, work: () => Promise<void>) {
    if (running.current) return;
    running.current = true;
    setBusy(name);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(e instanceof Refused ? e.message : (e as Error).message + " " + t("histLost"));
    } finally {
      running.current = false;
      setBusy("");
      after();
    }
  }
  return { busy, error, act, clear: () => setError("") };
}
