// The drawer of files and tables at the upper left of the flow. A press on a
// file or a table adds it as a source step, and so does dragging it onto the
// flow. Nothing is read before the drawer is opened.
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { CY, fromView, NW } from "../canvas/layout";
import { t } from "../core/i18n";
import { editorRead } from "../core/server";
import { add, redraw, state } from "../core/store";
import { guard, shut } from "../editor/menu";
import type { DrawerProps } from "../canvas/FilesButton";

/** How long before a list is called slow. */
const SLOW = 4000;
/** The tables which show before "Show more". */
const PART = 100;
const DRAGGED = "application/x-icebrewer-source";

type Kind = "file" | "ice";
interface Entry { name: string; dir: boolean; path: string }
interface Folder { folder: string; entries: Entry[]; total: number; truncated: boolean; problem: "" | "missing" | "denied"; error?: string }
interface Table { schema: string; name: string; selectable: boolean }
interface Catalog { tables: Table[]; capped: boolean; error?: string }

/** One answer of the server with what is said until it is here. */
function useAnswer<T extends { error?: string }>(route: string, body: object, wait: number) {
  const key = JSON.stringify(body);
  const [tried, setTried] = useState(0);
  const [got, setGot] = useState<{ key: string; data?: T; failed?: string } | null>(null);
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    let mine = true, late = 0;
    setSlow(false);
    const asked = setTimeout(() => {
      late = window.setTimeout(() => setSlow(true), SLOW);
      editorRead<T>(route, JSON.parse(key)).then(
        (data) => mine && setGot({ key, data: data.error ? undefined : data, failed: data.error }),
        (error) => mine && setGot({ key, failed: error.message }),
      ).finally(() => clearTimeout(late));
    }, wait);
    return () => { mine = false; clearTimeout(asked); clearTimeout(late); };
  }, [key, tried]);
  const here = got?.key === key ? got : null;
  return { data: here?.data, failed: here?.failed, slow, again: () => { setGot(null); setTried(tried + 1); } };
}

function Waiting({ failed, slow, again }: { failed?: string; slow: boolean; again: () => void }) {
  return (
    <div role="status">
      <p className={failed ? "error" : "mu"}>{failed ? t("filesFailed") + " " + failed : t(slow ? "filesSlow" : "filesReading")}</p>
      {failed || slow ? <button type="button" className="bt" onClick={again}>{t("filesRetry")}</button> : null}
    </div>
  );
}

/** A new source step which reads `value`, at the job's x. */
function place(kind: Kind, value: string, x: () => number) {
  guard.run(() => {
    shut();
    flushSync(() => {
      add(kind, x(), 0, undefined, undefined, undefined, undefined, (step) => void (step.c[0][1] = value));
      redraw();
    });
  }, null);
}

function Source({ kind, value, name, off, view }: { kind: Kind; value: string; name: string; off: boolean; view: DrawerProps["view"] }) {
  return (
    <button type="button" className="drItem" disabled={off} draggable={!off} title={name} data-value={value}
      onDragStart={(e) => {
        e.dataTransfer.setData(DRAGGED, JSON.stringify([kind, value]));
        e.dataTransfer.effectAllowed = "copy";
      }}
      onClick={() => place(kind, value, () => view.middle())}>
      {name}
    </button>
  );
}

function Files({ query, off, view }: { query: string; off: boolean; view: DrawerProps["view"] }) {
  const [folder, setFolder] = useState("");
  const [parts, setParts] = useState(1);
  const asked = query.trim();
  useEffect(() => setParts(1), [folder, asked]);
  // Each part is asked for by itself, so that those shown stay as they are.
  const rows = Array.from({ length: parts }, (_, i) => (
    <Part key={JSON.stringify([folder, asked, i])} folder={folder} query={asked} offset={i * PART} off={off} view={view}
      open={setFolder} more={i === parts - 1 ? () => setParts(parts + 1) : undefined} />
  ));
  const names = folder ? folder.split("/") : [];
  return (
    <>
      {!asked && (
        <nav className="drPath">
          <button type="button" className="tx" onClick={() => setFolder("")}>{t("filesTop")}</button>
          {names.map((name, i) => (
            <span key={i}>/ <button type="button" className="tx" onClick={() => setFolder(names.slice(0, i + 1).join("/"))}>{name}</button></span>
          ))}
        </nav>
      )}
      {rows}
    </>
  );
}

function Part({ folder, query, offset, off, view, open, more }: {
  folder: string; query: string; offset: number; off: boolean; view: DrawerProps["view"];
  open: (folder: string) => void; more?: () => void;
}) {
  // Typing is waited out before a search is asked.
  const answer = useAnswer<Folder>("folder", { job: state.job, folder, query, offset }, query ? 250 : 0);
  const data = answer.data;
  if (!data) return <Waiting {...answer} />;
  if (data.problem) return <p className="error" role="status">{t(data.problem === "denied" ? "filesDenied" : "filesMissing")}</p>;
  return (
    <>
      {!offset && !data.total ? <p className="mu">{t(query ? "filesNoMatch" : "filesEmptyFolder")}</p> : null}
      {data.entries.map((entry) => entry.dir
        ? <button key={entry.path} type="button" className="drItem drFolder" onClick={() => open(entry.path)}>{entry.name}/</button>
        : <Source key={entry.path} kind="file" value={entry.path} name={entry.name} off={off} view={view} />)}
      {more && offset + PART < data.total ? <button type="button" className="bt" onClick={more}>{t("filesMore")}</button> : null}
      {!offset && data.truncated ? <p className="mu">{t("filesCut")}</p> : null}
    </>
  );
}

function Tables({ query, off, view }: { query: string; off: boolean; view: DrawerProps["view"] }) {
  const answer = useAnswer<Catalog>("tables", {}, 0);
  const [shown, setShown] = useState(PART);
  if (!answer.data) return <Waiting {...answer} />;
  const asked = query.trim().toLowerCase();
  const found = answer.data.tables.filter((x) => (x.schema + "." + x.name).toLowerCase().includes(asked));
  return (
    <>
      {!found.length ? <p className="mu">{t(asked ? "filesNoMatch" : "filesEmptyCatalog")}</p> : null}
      {found.slice(0, shown).map((x, i) => (
        <div key={x.schema + "." + x.name} className="drGroup">
          {found[i - 1]?.schema !== x.schema ? <p className="drSchema">{x.schema}</p> : null}
          <Source kind="ice" value={x.schema + "." + x.name} name={x.name} off={off || !x.selectable} view={view} />
        </div>
      ))}
      {found.length > shown ? <button type="button" className="bt" onClick={() => setShown(shown + PART)}>{t("filesMore")}</button> : null}
      {answer.data.capped ? <p className="mu">{t("filesCapped")}</p> : null}
    </>
  );
}

export function Drawer({ view, off, close }: DrawerProps) {
  const [tab, setTab] = useState<"files" | "tables">("files");
  const [query, setQuery] = useState("");
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => box.current!.focus(), []);
  useEffect(() => {
    const flow = view.elements!.vw;
    const over = (e: DragEvent) => {
      if (off || !e.dataTransfer?.types.includes(DRAGGED)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
    };
    const drop = (e: DragEvent) => {
      const given = e.dataTransfer?.getData(DRAGGED);
      if (off || !given) return;
      e.preventDefault();
      const [kind, value] = JSON.parse(given) as [Kind, string];
      const at = view.point(e);
      place(kind, value, () => Math.max(6, fromView({ x: at.x - NW / 2, y: at.y - CY }).x));
    };
    flow.addEventListener("dragover", over);
    flow.addEventListener("drop", drop);
    return () => { flow.removeEventListener("dragover", over); flow.removeEventListener("drop", drop); };
  }, [off, view]);
  return (
    <>
      <div className="drTop">
        <div className="tabs" role="tablist">
          {(["files", "tables"] as const).map((name) => (
            <button key={name} type="button" role="tab" data-drawer={name} aria-selected={tab === name}
              onClick={() => { setTab(name); setQuery(""); }}>{t(name === "files" ? "filesTab" : "tablesTab")}</button>
          ))}
        </div>
        <button type="button" className="tx" id="filesClose" onClick={close}>{t("close")}</button>
      </div>
      <input ref={box} type="search" id="filesSearch" value={query} aria-label={t(tab === "files" ? "filesSearch" : "tablesSearch")}
        placeholder={t(tab === "files" ? "filesSearch" : "tablesSearch")} onChange={(e) => setQuery(e.target.value)} />
      <p className="mu drHint">{t("filesHint")}</p>
      <div className="drList">
        {tab === "files" ? <Files query={query} off={off} view={view} /> : <Tables query={query} off={off} view={view} />}
      </div>
    </>
  );
}
