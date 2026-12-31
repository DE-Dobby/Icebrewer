// The chosen step: its settings in the column on the right (.setPane) and its
// result in the drawer under the canvas (.resPane). Both stand inside #ins,
// which has no box of its own (styles/work.css places the two).
import { strayName } from "../core/store";
import { has } from "../core/can";
import { fetchPreview } from "./preview";
import { ReadStep } from "./ReadStep";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { t } from "../core/i18n";
import { edit, remove, setTab, stepId, use } from "../core/store";
import { FailNote, ErrorLine, PreviousError, Result, SampleSlot } from "./Result";
import { finishStep } from "./frame";
import { Aside } from "./Aside";
import { hasRows, ReadButton, rowsReady, StepRows } from "./StepRows";
import { phaseLabel } from "../core/outcome";
import { reach } from "../core/graph";
import { LinePanel } from "./LinePanel";
import { ColumnsBelow } from "../dialogs/assist/ColumnsBelow";
import { Pieces } from "../search";
import { SourceOptions } from "./SourceOptions";
import { PlaceStep } from "../ui/PlaceStep";
import { TakenTables } from "../steps/collect/Taken";
import { stepDefs, searchTab } from "./registry";
import { open as openPreview } from "../flow/state";
import { useEditor } from "./useEditor";
import { Station } from "../canvas/Station";
import { station } from "../canvas/cards";
import { bandOf } from "../core/kinds";
import { EditorPart } from "./EditorPart";

/** The whole name under its box, where the box cuts it off. */
function FullName({ name }: { name: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const measure = () => {
    const box = document.getElementById("nm") as HTMLInputElement | null;
    if (box && ref.current) ref.current.hidden = box.scrollWidth <= box.clientWidth + 1;
  };
  useLayoutEffect(measure);
  useEffect(() => {
    const sizes = new ResizeObserver(measure);
    sizes.observe(ref.current!.closest(".setPane")!);
    return () => sizes.disconnect();
  }, []);
  return <div id="fullName" ref={ref} style={{ overflowWrap: "anywhere" }}>{name}</div>;
}

const BAND = { collect: "co", transform: "tr", serve: "sv" } as const;

export function Inspector() {
  const s = useEditor();
  const [shut, setShut] = useState(false);
  // The step, with nothing to show, whose drawer was asked for all the same.
  const [asked, setAsked] = useState(0);
  const step = s.sel, n = step === null ? undefined : s.N[step];
  const edits = has("jobs.edit");
  if (s.es !== null && s.E[s.es]) return <div className="setPane"><EditorPart><LinePanel index={s.es} /></EditorPart></div>;
  // Nothing is said of the steps before the job has been read.
  if (step === null || !n)
    return (
      <div className="resPane shut">
        <div className="resHead">
          <b>{t("result")}</b>
          <p className="mu">{edits && (s.baseline || s.unopened) ? t("help") : ""}</p>
        </div>
      </div>
    );
  if (!edits) return <EditorPart><ReadStep step={step} /></EditorPart>;
  const Search = searchTab.Panel;
  const searchable = !!Search && n.t === "load" && Object.keys(s.N).some((k) => s.N[k].t === "embed" && reach(s.E, k, step));
  const id = stepId(n), Panel = stepDefs[n.t]?.Panel;
  const parents = s.E.filter((e) => e[1] === step).map((e) => s.N[e[0]].n);
  // Under the result.
  const pieces = n.t === "split" ? <EditorPart key={"pieces " + id}><Pieces step={step} n={n} /></EditorPart> : null;
  // With nothing to show yet, the drawer waits shut until it is asked for.
  // A source which reads only changed rows offers to read them there.
  const sample = hasRows(n.t) && rowsReady(step);
  const bare = s.tab === "main" && !sample && !(n.record || n.sn?.length || n.v || n.error || pieces || (n.t === "db" && n.incremental));
  const open = !shut && (!bare || asked === id);
  const show = (tab: "main" | "search") => {
    setShut(false);
    setAsked(id);
    setTab(tab);
  };
  return (
    <>
      <div className="setPane">
        <div data-bar="">
          <div className="ih">
            <Station {...station(BAND[bandOf(n.t)], n.t, "new")} />
            <input
              key={id} id="nm" title={n.n}
              aria-label={t("stepName")}
              value={n.n}
              onInput={(e) => {
                const text = e.currentTarget.value;
                edit(() => {
                  n.defaultTitle = false;
                  n.n = text;
                }, `${id}:name`);
              }}
            />
            <span className="sp"></span>
            <button className="tx" id="del" onClick={remove}>{t("remove")}</button>
          </div>
          <FullName name={n.n} />
        </div>
        {n.record?.status === "blocked" && <p>{phaseLabel(n.record)}</p>}
        <PreviousError n={n} />
        <div key={"error " + id} style={{ display: "contents" }}>
          <EditorPart><ErrorLine step={step} n={n} /><FailNote step={step} n={n} /></EditorPart>
        </div>
        {/* What a panel would read from a database or a server waits until one of these is touched. */}
        <div key={"cfg " + id} style={{ display: "contents" }} onPointerDownCapture={use} onFocusCapture={use}>
          {parents.length > 0 && <p className="mu" id="stepInputs">{t("stepInputs", { names: parents.join(", ") })}</p>}
          {strayName(step) ? <p className="error" id="sqlName" role="alert">{strayName(step)}</p> : null}
          <EditorPart><Aside step={step} /></EditorPart>
          <EditorPart><PlaceStep step={step} /></EditorPart>
          <EditorPart><TakenTables step={step} /></EditorPart>
          {Panel ? <EditorPart><Panel step={step} n={n} /></EditorPart> : null}
          <EditorPart><SourceOptions step={step} n={n} /></EditorPart>
          {["agg", "dd", "chk"].includes(n.t) ? <EditorPart><ColumnsBelow step={step} n={n} /></EditorPart> : null}
          {n.insert ? (
            <button id="applyInsertion" className="bt p" onClick={() => void finishStep()}>{t("beforeStep").replace("{name}", () => s.N[n.insert!.b]?.n || n.insert!.b)}</button>
          ) : null}
        </div>
      </div>
      <div className={"resPane" + (open ? "" : " shut")}>
        <div className="resHead">
          <button className="fold" aria-expanded={open} aria-label={t(n.t === "load" ? "snapshot" : "result")} onClick={() => {
            if (open) setShut(true);
            else show("main");
          }}>
            {open ? "⌄" : "⌃"}
          </button>
          <b className="resName" title={n.n}>{n.n}</b>
          <div className="tabs" role="tablist">
            <button role="tab" data-b="main" aria-selected={s.tab === "main"} onClick={() => show("main")}>
              {t(n.t === "load" ? "snapshot" : "result")}
            </button>
            {searchable ? <button role="tab" data-b="search" aria-selected={s.tab === "search"} onClick={() => show("search")}>{t("trySearch")}</button> : null}
          </div>
          <span className="sp"></span>
          {s.tab === "main" && hasRows(n.t) ? <EditorPart><ReadButton step={step} open={() => show("main")} /></EditorPart> : null}
          {s.tab !== "search" ? <EditorPart><SampleSlot step={step} n={n} /></EditorPart> : null}
          <button className="tx" id="previewStep" disabled={s.busy || !!s.rawConflict} onPointerEnter={fetchPreview} onFocus={fetchPreview} onClick={() => openPreview(step)}>{t("preview")}</button>
        </div>
        <div className="resBody" hidden={!open}>
          {/* What was found goes with the table it was found in, and with a newer run, which builds the index anew. */}
          {s.tab === "search" && searchable
            ? <div key={JSON.stringify(["search", id, n.c[0][1], s.runs[0]?.run_id, s.runs[0]?.started, s.runs[0]?.status])} style={{ display: "contents" }}><EditorPart><Search step={step} n={n} /></EditorPart></div>
            : <div key={"main " + id} style={{ display: "contents" }}>{hasRows(n.t) ? <EditorPart><StepRows step={step} type={n.t} /></EditorPart> : null}<EditorPart><Result step={step} n={n} pieces={pieces} sampled={sample} /></EditorPart></div>}
        </div>
      </div>
    </>
  );
}
