// The requests of the sign-in and admin screens, and what every one of them
// does about an answer which comes late, a second press and a refusal.
import { useCallback, useEffect, useRef, useState } from "react";
import { readData, send } from "../api/client.ts";
import type { Operation } from "../core/can.ts";
import { t } from "../core/i18n.ts";

export class Refusal extends Error {
  status: number;
  data: Record<string, unknown>;
  constructor(message: string, status: number, data: Record<string, unknown>) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

export async function ask<T>(operation: Operation, body: object = {}, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await send(operation, body, signal);
  } catch (e) {
    if ((e as Error).name === "TypeError") throw Error(t("serverDown"));
    throw e;
  }
  const data = await readData<Record<string, unknown>>(response);
  if (!response.ok || data?.error)
    throw new Refusal(String(data?.error || t("answerUnreadable")), response.status, data ?? {});
  return data as T;
}

export const signOut = () => ask<{ provider_url?: string | null }>("logout");

/** What a screen reads. Only the answer to the newest request is taken, so that
 * a slow earlier one, or one which comes after the screen was left, says nothing. */
export function useLoad<T>(load: () => Promise<T>, keys: unknown[]) {
  const [state, setState] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true });
  const newest = useRef(0);
  const current = useRef(load);
  current.current = load;
  const reload = useCallback(async () => {
    const number = ++newest.current;
    setState((s) => ({ data: s.data, loading: true }));
    try {
      const data = await current.current();
      if (number === newest.current) setState({ data, loading: false });
    } catch (e) {
      if (number === newest.current) setState((s) => ({ data: s.data, error: (e as Error).message, loading: false }));
    }
  }, []);
  useEffect(() => {
    reload();
    return () => void newest.current++;
  }, keys);
  return { ...state, reload };
}

/** One change at a time: a second press while the first is on its way does
 * nothing, and the failure stays until the next press. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const running = useRef(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => void (alive.current = false);
  }, []);
  const run = useCallback(async <T>(work: () => Promise<T>, done?: (value: T) => void) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError("");
    try {
      const value = await work();
      if (alive.current) done?.(value);
    } catch (e) {
      if (alive.current) setError((e as Error).message);
    } finally {
      running.current = false;
      if (alive.current) setBusy(false);
    }
  }, []);
  return { busy, error, setError, run };
}
