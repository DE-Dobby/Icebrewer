import { useEffect, useMemo, useRef, useState } from "react";
import { t } from "../../core/i18n";
import { stepAsk, stepSignature } from "../../core/steps";
import { num } from "../../core/values";
import { useSynced } from "../../ui/synced";
import type { Row } from "./logic";
import { era, values as cache, type Values } from "./state";

export type Open = { row: number; what: string; search: string; load?: boolean };
type Props = { step: string; column: string; open: Open; id: string; row: () => Row; edit: (mutate: (row: Row) => void) => void };
type View = { data: Values } | { message: string; load?: boolean } | null;

function Option(props: { label: string; count: number | null | undefined; checked: boolean; toggle: (on: boolean) => void; focus: string }) {
  const ref = useSynced<HTMLInputElement, "checked">("checked", props.checked);
  return (
    <label className="sfOption" title={props.label}>
      <input ref={ref} type="checkbox" defaultChecked={props.checked} data-f={props.focus} onInput={(e) => props.toggle(e.currentTarget.checked)} />
      <span>{props.label}</span>
      <small>{props.count == null ? "" : num(props.count)}</small>
    </label>
  );
}

// The input's values with their row counts. Only the first 200 come back.
// row() is the condition being edited and edit(mutate) changes it.
export function ValueList({ step, column, open, id, row, edit }: Props) {
  const [view, setView] = useState<View>(null);
  const [query, setQuery] = useState(open.search.toLowerCase());
  const pop = useRef<HTMLDivElement>(null), input = useRef<HTMLInputElement>(null);
  const timer = useRef<number>(undefined);
  const asks = useRef(0);
  const signature = useMemo(() => stepSignature(step), []);

  async function ask(search: string, load?: boolean) {
    const cacheKey = JSON.stringify([signature, column, search]);
    let data = cache.get(cacheKey);
    const asked = era, mine = ++asks.current;
    if (!data) {
      setView({ message: t("condReadingValues") });
      data = await stepAsk<Values>(step, { mode: "values", column, search, load: load || open.load })
        .catch((e) => ({ error: e.message }) as Values);
      if (asked !== era || !pop.current?.isConnected) return;
      // An older answer may come last.
      const late = mine !== asks.current || search !== input.current!.value;
      if (data.deferred) return late ? undefined : setView({ message: t("condValuesDeferred"), load: true });
      if (data.error) return late ? undefined : setView({ message: data.error });
      if (load) open.load = true;
      data.complete = !search && data.distinct <= data.values.length;
      cache.set(cacheKey, data);
      // A whole list answers whatever is typed by now.
      if (late && !data.complete) return;
    }
    setQuery(input.current!.value.toLowerCase());
    setView({ data });
  }
  // Read anew after a run. The box stays, and so does the focus in it.
  useEffect(() => {
    queueMicrotask(() => ask(input.current!.value));
    return () => clearTimeout(timer.current);
  }, [era]);

  const data = view && "data" in view ? view.data : null;
  // The names stay as listed while boxes are ticked.
  const { names, extra } = useMemo(() => {
    if (!data) return { names: [] as string[], extra: [] as string[] };
    const listed = new Set(data.values.map((v) => v[0]));
    // Picked values stay visible when the input no longer lists them.
    const extra = (row().list || []).filter((v) => !listed.has(v));
    return { extra, names: [...extra, ...listed].filter((v) => v.toLowerCase().includes(query)) };
  }, [data, query]);
  const counts = new Map(data?.values);
  const now = data && row();
  const matching = data && (data.complete ? data.values.filter((v) => v[0].toLowerCase().includes(query)).length : data.distinct);

  return (
    <div className="sfPop" ref={pop}>
      <input
        ref={input}
        type="search"
        aria-label={t("condFindValue")}
        placeholder={t("condFindValue")}
        defaultValue={open.search}
        data-f={`${id}:find`}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.preventDefault();
        }}
        onInput={(e) => {
          e.stopPropagation();
          const value = e.currentTarget.value;
          open.search = value;
          clearTimeout(timer.current);
          const all = cache.get(JSON.stringify([signature, column, ""]));
          if (all?.complete) {
            setQuery(value.toLowerCase());
            return setView({ data: all });
          }
          timer.current = window.setTimeout(() => ask(value), 300);
        }}
      />
      <div className="sfList">
        {view && "message" in view && (
          <>
            <p className="sfNote">{view.message}</p>
            {view.load && (
              <button type="button" className="bt" data-f={`${id}:loadValues`} onClick={() => ask(input.current!.value, true)}>
                {t("condLoadValues")}
              </button>
            )}
          </>
        )}
        {data && now && (
          <>
            {names.map((v, j) => (
              <Option
                key={v}
                label={v}
                count={counts.get(v)}
                checked={!!now.list?.includes(v)}
                focus={`${id}:v:${j}`}
                toggle={(on) =>
                  edit((target) => {
                    target.list = (target.list || []).filter((x) => x !== v);
                    if (on) target.list.push(v);
                  })
                }
              />
            ))}
            <Option
              label={t("condEmptyValue")}
              count={data.blank}
              checked={!!now.empty}
              focus={`${id}:v:empty`}
              toggle={(on) => edit((target) => void (target.empty = on))}
            />
          </>
        )}
      </div>
      {data && !matching && !extra.length ? (
        <p className="sfNote">{t("fieldNoMatch")}</p>
      ) : data && matching! > data.values.length && !data.complete ? (
        <p className="sfNote">{t("condFirst", { shown: num(data.values.length), total: num(data.distinct) })}</p>
      ) : null}
    </div>
  );
}
