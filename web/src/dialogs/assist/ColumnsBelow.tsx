// Under a step's fields: the columns of its input, to put into a field, and the
// two lists which the fields suggest from.
import { useEffect, useRef, useState } from "react";
import { t } from "../../core/i18n";
import { editorRead } from "../../core/server";
import { serialize, state } from "../../core/store";
import { stepSignature } from "../../core/steps";
import type { Step } from "../../core/types";
import { inserted, matching } from "./logic";

type Column = { name: string; type: string };

// Both parts below ask at the same moment for the same columns: one request.
const asked = new Map<string, Promise<any>>();
function readSchema(step: string) {
  const body = { steps: serialize(), key: step }, id = JSON.stringify(body);
  let answer = asked.get(id);
  if (!answer) {
    answer = editorRead("schema", body).catch(() => null).finally(() => asked.delete(id));
    asked.set(id, answer);
  }
  return answer;
}

export function ColumnsBelow({ step, n }: { step: string; n: Step }) {
  const [found, setFound] = useState<Column[]>([]);
  const [search, setSearch] = useState("");
  const parents = state.E.filter((e) => e[1] === step).map((e) => e[0]);
  const shown = parents.length > 0 && ["filt", "agg", "dd", "chk", "sql", "embed"].includes(n.t);
  const signature = shown ? stepSignature(step) + parents.map((_, i) => stepSignature(step, i)).join() : "";
  const target = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const fields = () => document.getElementById("ins")!;
  // Without a field to put a name into there is no list, as with most check steps.
  const [hasField, setHasField] = useState(false);
  useEffect(() => setHasField(n.t === "filt" || !!fields()?.querySelector('[list="knownColumns"],textarea')));
  useEffect(() => {
    if (!shown) return;
    const panel = fields();
    const note = (e: Event) => {
      const field = e.target as HTMLInputElement;
      if (field.matches('[list="knownColumns"],textarea')) target.current = field;
    };
    panel.addEventListener("focusin", note);
    return () => panel.removeEventListener("focusin", note);
  }, [shown]);
  useEffect(() => {
    if (!shown) return;
    let current = true;
    readSchema(step)
      .then((data) => {
        if (current && data?.inputs) setFound(Object.values(data.inputs as Record<string, Column[]>).flat());
      });
    return () => void (current = false);
  }, [signature]);
  if (!shown || !hasField) return null;
  const pick = (name: string) => {
    const panel = fields();
    const field = target.current?.isConnected ? target.current : panel.querySelector<HTMLTextAreaElement>('[list="knownColumns"],textarea');
    if (!field) return;
    const text = inserted(name, field.tagName === "TEXTAREA" || n.t === "filt");
    field.focus();
    // An embed step reads one column: the name takes the place of the one there.
    if (n.t === "embed") field.select();
    field.setRangeText(text, field.selectionStart!, field.selectionEnd!, "end");
    field.dispatchEvent(new Event("input", { bubbles: true }));
  };
  return (
    <details id="columnPicker" style={{ visibility: found.length ? "visible" : "hidden" }}>
      <summary>{t("columns")}</summary>
      <input type="search" aria-label={t("findColumn")} placeholder={t("findColumn")} value={search} onInput={(e) => setSearch(e.currentTarget.value)} onChange={() => {}} />
      <div>
        {matching(found, search).map((c, i) => (
          <button key={i + c.name} className="tx" onClick={() => pick(c.name)}>
            {c.name + " · " + c.type}
          </button>
        ))}
      </div>
    </details>
  );
}

export function KnownLists({ step }: { step: string }) {
  const [found, setFound] = useState<Column[]>([]);
  const parents = state.E.filter((e) => e[1] === step).map((e) => e[0]);
  // The old page reads the input's columns only for the steps which pick them.
  const read = parents.length > 0 && ["filt", "agg", "dd", "chk", "sql", "embed"].includes(state.N[step].t);
  const signature = read ? parents.map((_, i) => stepSignature(step, i)).join() : "";
  useEffect(() => {
    if (!read) return;
    let current = true;
    readSchema(step)
      .then((data) => {
        if (current && data?.inputs) setFound(Object.values(data.inputs as Record<string, Column[]>).flat());
      });
    return () => void (current = false);
  }, [signature]);
  const known = found.length
    ? found.map((c) => [c.name, c.type])
    : parents.flatMap((k) => state.N[k].h || []).map((name) => [name, name]);
  const tables = Object.values(state.N).flatMap((m) => [m.raw, ["ice", "load"].includes(m.t) && m.c[0][1]]).filter(Boolean) as string[];
  return (
    <>
      <datalist id="knownColumns">
        {[...new Map(known as [string, string][])].map(([name, label]) => (
          <option key={name} value={name}>
            {label}
          </option>
        ))}
      </datalist>
      <datalist id="knownTables">
        {[...new Set(tables)].map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </datalist>
    </>
  );
}
