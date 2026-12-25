import { useLayoutEffect, useReducer, useRef } from "react";
import { fill, t, type Key } from "../../core/i18n";
import { docFound, docView, shownDocs, STATES, type Doc, type DocState, type Record_ } from "./model";

const WORDS: Record<DocState, Key> = {
  new: "docNew", changed: "docChanged", same: "docSame", removed: "docRemoved", unreadable: "docUnreadable",
};
const count = (n: number) => n.toLocaleString();

function Row({ d }: { d: Doc }) {
  const pieces =
    d.pieces == null ? "" : fill(t(d.state === "unreadable" ? "docKept" : "docPieces"), { count: count(d.pieces) });
  return (
    <li>
      <div>
        {d.name}
        {d.reason ? <small className="docWhy">{d.reason}</small> : null}
        {d.state === "unreadable" && !d.pieces ? null : <small>{pieces}</small>}
      </div>
      <span className="docState" data-state={d.state}>{t(WORDS[d.state])}</span>
    </li>
  );
}

/** `view` names the table or preview, so that filters stay while it is drawn again. */
export function DocCard({ view: key, record, id = "documents" }: { view: string; record: Record_ | null | undefined; id?: string }) {
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const box = useRef<HTMLElement>(null);
  const focus = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (focus.current) box.current?.querySelector<HTMLElement>(focus.current)?.focus();
    focus.current = null;
  });
  const found = docFound(record);
  if (!found) return null;
  const view = docView(key, found);
  const same = found.same ?? 0;
  const shown = shownDocs(found, view);
  const listed = found.list.length;
  const partial = found.total != null && found.total > listed;
  const again = (selector: string) => {
    focus.current = selector;
    redraw();
  };
  return (
    <section className="docCard" id={id} ref={box}>
      <h3>
        {found.total == null
          ? fill(t("docLeftOut"), { count: count(found.unreadable!) })
          : fill(t("docTitle"), { total: count(found.total) })}
      </h3>
      {found.total == null ? null : (
        <div className="docCounts" role="group" aria-label={t("docFilter")}>
          {STATES.filter((s) => found[s]).map((s) => (
            <button
              key={s}
              type="button"
              data-state={s}
              aria-pressed={view.only === s}
              onClick={() => {
                view.only = view.only === s ? null : s;
                again(`.docCounts [data-state="${s}"]`);
              }}
            >
              {`${t(WORDS[s])} ${count(found[s]!)}`}
            </button>
          ))}
        </div>
      )}
      {shown.length ? (
        <ul tabIndex={0} aria-label={t("docList")}>
          {shown.map((d, i) => <Row key={i} d={d} />)}
        </ul>
      ) : null}
      {!view.only && same ? (
        <div className="docFold">
          <span>{fill(t("docSameRows"), { count: count(same) })}</span>
          <button
            type="button"
            className="bt"
            data-fold=""
            aria-expanded={view.open}
            onClick={() => {
              view.open = !view.open;
              again("[data-fold]");
            }}
          >
            {view.open ? t("docHide") : t("docShow")}
          </button>
        </div>
      ) : null}
      {partial ? <p>{fill(t("docFirst"), { count: count(listed) })}</p> : null}
    </section>
  );
}
