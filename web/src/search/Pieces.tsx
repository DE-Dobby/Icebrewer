// The pieces of a Split, as cards, under its settings or its result.
import { useEffect, useLayoutEffect, useReducer, useRef } from "react";
import { can, useMe } from "../core/can";
import { reach } from "../core/graph";
import { fill, t } from "../core/i18n";
import { editorRead, onStale } from "../core/server";
import { stepSignature } from "../core/steps";
import { redraw, serialize, state } from "../core/store";
import { num } from "../core/values";
import type { PanelProps } from "../editor/registry";
import { useEditor } from "../editor/useEditor";

interface Entry { loading: boolean; data: any; done?: Promise<void> }
const views = new Map<string, { document: string | null; show: number; table: boolean }>();
const answers = new Map<string, Entry>();
// An answer read before the files changed is asked again.
let stale = 0;
onStale(() => {
  stale++;
  answers.clear();
  redraw();
});

const Line = ({ children, className }: { children: React.ReactNode; className?: string }) => <p className={className}>{children}</p>;

// What comes next, said where the result is read.
function Next({ step }: { step: string }) {
  const load = Object.keys(state.N).find((k) => state.N[k].t === "load" && reach(state.E, step, k));
  // A job which has not run since it was opened has no state at all.
  const s = load && (state.S[load] || "new");
  if (!s || !["ok", "new", "stale"].includes(s)) return null;
  if (s !== "ok") return <Line className="mu">{t("pcRunNext")}</Line>;
  const record = state.N[load!].record;
  const left = record?.documents ? record.documents.unreadable : record?.unreadable?.length;
  return (
    <>
      {left > 0 && <Line className="error">{fill(t("pcLeftOut"), { count: num(left) })}</Line>}
      <Line className="mu">{t("pcSearchNext")}</Line>
    </>
  );
}

export function Pieces({ step: key, n }: PanelProps) {
  useEditor();
  useMe();
  // Pieces are read as a preview, which an editor makes.
  const reads = can("step");
  const [, again] = useReducer((x: number) => x + 1, 0);
  const connected = state.E.some((e) => e[1] === key);
  if (!views.has(key)) views.set(key, { document: null, show: 50, table: false });
  const view = views.get(key)!;
  const signature = connected ? JSON.stringify([stepSignature(key), n.c.map((c) => c[1]), view.document, view.show]) : "";
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => void (alive.current = false);
  }, []);
  // The settings and the result have each their own panel, so whoever waits for
  // an answer is told, not only who asked.
  // Only of the last asked: an older answer may come last.
  const latest = useRef<Entry | null>(null);
  const tell = (entry: Entry) => {
    latest.current = entry;
    void entry.done!.then(() => {
      if (latest.current !== entry) return;
      shown.current = { ...entry, signature };
      if (alive.current) again();
    });
  };
  const ask = (load = false) => {
    const known = answers.get(signature);
    if (known && !(load && !known.loading)) {
      if (known.loading) tell(known);
      // The other tab read it: kept here too, in case the next reading fails.
      else shown.current = { ...(latest.current = known), signature };
      return;
    }
    // What was read before stays on screen while the same is read again.
    const entry: Entry = { loading: true, data: shown.current?.signature === signature ? shown.current.data : null };
    // Pieces which were read stay through a failed reading, but not where the reader asked for it.
    const prior = !load && entry.data && !entry.data.error && !entry.data.deferred ? entry.data : null;
    answers.set(signature, entry);
    if (answers.size > 20) answers.delete(answers.keys().next().value!);
    entry.done = editorRead("step", { job: state.job, revision: state.revision, steps: serialize(), key, want: "pieces", document: view.document, show: view.show, load })
      .catch((e) => ({ error: e.message }))
      .then((got) => {
        const data = got.error && prior ? { ...prior, unanswered: true } : got;
        entry.loading = false;
        entry.data = data;
        // A problem may pass, so it is asked again next time.
        if ((data.error || data.busy || data.unanswered) && answers.get(signature) === entry) answers.delete(signature);
      });
    tell(entry);
    again();
  };
  // A failed answer is not kept, but stays on screen until something changes.
  const shown = useRef<(Entry & { signature: string }) | null>(null);
  const asked = useRef<string | null>(null);
  const askedAt = useRef(stale);
  // A choice of the user is asked at once, and the focus goes back to its
  // control when the answer replaces the sentence "loading".
  const chosen = useRef<string | null>(null);
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!reads || !connected || (asked.current === signature && askedAt.current === stale)) return;
    askedAt.current = stale;
    // Only typing is waited for.
    if (asked.current === signature) return ask();
    // The first look is at once; typed settings are waited for.
    if (asked.current === null || chosen.current) {
      asked.current = signature;
      return ask();
    }
    const timer = setTimeout(() => {
      asked.current = signature;
      ask();
    }, 600);
    return () => clearTimeout(timer);
  }, [signature, stale, reads]);

  const entry = answers.get(signature) ?? shown.current;
  const data = entry?.data;
  useLayoutEffect(() => {
    if (!chosen.current || asked.current !== signature || !data) return;
    const find = (id: string) => section.current!.querySelector<HTMLElement>(`[data-f="${id}"]`);
    // "More" is gone once every piece shows.
    if (document.activeElement === document.body) (find(chosen.current) || find("pc:document"))?.focus({ preventScroll: true });
    chosen.current = null;
  });
  const press = (fn: () => void) => () => { fn(); again(); };
  let body: React.ReactNode;
  if (!connected) body = <Line className="mu">{t("pcConnect")}</Line>;
  else if (!data) body = <Line className="mu">{t("pcLoading")}</Line>;
  else if (data.error) body = <Line className="error">{data.error}</Line>;
  else if (data.deferred)
    body = (
      <>
        <Line className="mu">{t("pcLarge")}</Line>
        <button type="button" className="bt" data-f="pc:look" onClick={() => ask(true)}>{t("pcLook")}</button>
      </>
    );
  else
    body = (
      <>
        <Next step={key} />
        <Line>{fill(t("pcSummary"), { count: num(data.total), chars: num(data.longest) })}</Line>
        <div className="pcBar">
          <select data-f="pc:document" aria-label={t("pcDocument")} value={view.document ?? ""}
            onChange={(e) => { chosen.current = "pc:document"; view.document = e.target.value || null; view.show = 50; again(); }}>
            <option value="">{fill(t("pcAll"), { count: num(data.documentCount) })}</option>
            {data.documents.map(([name, count]: [string, number]) => <option key={name} value={name}>{name + " (" + num(count) + ")"}</option>)}
          </select>
          <button type="button" className="bt" data-f="pc:view" onClick={press(() => void (view.table = !view.table))}>
            {t(view.table ? "pcCards" : "pcRows")}
          </button>
        </div>
        {data.documentCount > data.documents.length && (
          <Line className="mu">{fill(t("pcNamed"), { count: num(data.documentCount), shown: num(data.documents.length) })}</Line>
        )}
        {data.cards.length < data.matching && (
          <Line className="mu">{fill(t("pcShown"), { count: num(data.matching), shown: num(data.cards.length) })}</Line>
        )}
        {view.table ? (
          <div className="sc">
            <table>
              <tbody>
                <tr>{data.columns.map((c: string, i: number) => <th key={i}>{c}</th>)}</tr>
                {data.rows.map((r: any[], i: number) => <tr key={i}>{r.map((x, j) => <td key={j}>{String(x)}</td>)}</tr>)}
              </tbody>
            </table>
          </div>
        ) : data.cards.map((card: any) => {
          const place = [card.document, ...(card.heading ? card.heading.split(" > ") : []),
            card.page == null ? null : fill(/\.pptx$/i.test(card.document) ? t("searchSlide") : t("searchPage"), { page: card.page })]
            .filter(Boolean).join(" › ");
          return (
            <article key={card.number} className="pcCard">
              <div className="pcHead">
                <b>{num(card.number)}</b>
                <span>{place}</span>
                <small>{fill(t("pcChars"), { count: num(card.chars) })}</small>
              </div>
              <div className="pcText">
                {card.repeated && <span className="pcDim" title={t("pcRepeated")}>{card.repeated}</span>}
                {card.text}
              </div>
            </article>
          );
        })}
        {data.cards.length < data.matching && view.show < 500 && (
          <button type="button" className="bt" data-f="pc:more" onClick={press(() => { chosen.current = "pc:more"; view.show += 50; })}>{t("pcMore")}</button>
        )}
      </>
    );
  return reads && <section ref={section} className="pieces" id="pieces" aria-label={t("pcTitle")}>{body}</section>;
}
