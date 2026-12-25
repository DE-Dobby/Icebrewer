// The settings column: name, tabs and the chosen step's panel.
import { useEffect, useLayoutEffect, useRef } from "react";
import { t } from "../core/i18n";
import { edit, remove, setTab, stepId } from "../core/store";
import { ErrorLine, PreviousError, Result, SampleSlot } from "./Result";
import { finishInsert } from "../core/insert";
import { phaseLabel } from "../core/outcome";
import { reach } from "../core/graph";
import { LinePanel } from "./LinePanel";
import { ColumnsBelow } from "../dialogs/assist/ColumnsBelow";
import { Pieces } from "../search";
import { SourceOptions } from "./SourceOptions";
import { PlaceStep } from "../ui/PlaceStep";
import { stepDefs, searchTab } from "./registry";
import { open as openPreview } from "../flow/state";
import { useEditor } from "./useEditor";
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
    sizes.observe(document.getElementById("ins")!);
    return () => sizes.disconnect();
  }, []);
  return <div id="fullName" ref={ref} style={{ overflowWrap: "anywhere" }}>{name}</div>;
}

export function Inspector() {
  const s = useEditor();
  const step = s.sel, n = step === null ? undefined : s.N[step];
  if (s.es !== null && s.E[s.es]) return <EditorPart><LinePanel index={s.es} /></EditorPart>;
  // Nothing is said of the steps before the job has been read.
  if (step === null || !n) return <p className="mu">{s.baseline || s.unopened ? t("help") : ""}</p>;
  const Search = searchTab.Panel;
  const searchable = !!Search && n.t === "load" && Object.keys(s.N).some((k) => s.N[k].t === "embed" && reach(s.E, k, step));
  const id = stepId(n), Panel = stepDefs[n.t]?.Panel;
  const parents = s.E.filter((e) => e[1] === step).map((e) => s.N[e[0]].n);
  // Under the settings, and on the result above what the last run says.
  const pieces = n.t === "split" ? <EditorPart key={"pieces " + id}><Pieces step={step} n={n} /></EditorPart> : null;
  return (
    <>
      <div data-bar="">
        <div className="ih">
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
          {s.tab === "main" ? <EditorPart><SampleSlot step={step} n={n} /></EditorPart> : null}
          <button className="tx" id="del" onClick={remove}>{t("remove")}</button>
        </div>
        <FullName name={n.n} />
        <div className="tabRow">
          <div className="tabs" role="tablist">
            {searchable ? <button role="tab" data-b="search" aria-selected={s.tab === "search"} onClick={() => setTab("search")}>{t("trySearch")}</button> : null}
            <button role="tab" data-b="main" aria-selected={s.tab === "main"} onClick={() => setTab("main")}>
              {t(n.t === "load" ? "snapshot" : "result")}
            </button>
            <button role="tab" data-b="cfg" aria-selected={s.tab === "cfg"} onClick={() => setTab("cfg")}>
              {t("settings")}
            </button>
          </div>
            <button className="tx" id="previewStep" disabled={s.busy || !!s.rawConflict} onClick={() => openPreview(step)}>{t("preview")}</button>
        </div>
      </div>
      {/* On the result they stand lower, under what is said about the rows. */}
      {s.tab !== "main" && n.record?.status === "blocked" && <p>{phaseLabel(n.record)}</p>}
      {s.tab !== "main" && <PreviousError n={n} />}
      {/* What was found goes with the table it was found in, and with a newer run, which builds the index anew. */}
      {s.tab === "search" && searchable && <div key={JSON.stringify(["search", id, n.c[0][1], s.runs[0]?.run_id, s.runs[0]?.started, s.runs[0]?.status])} style={{ display: "contents" }}><EditorPart><Search step={step} n={n} /></EditorPart></div>}
      {s.tab === "main" && <div key={"main " + id} style={{ display: "contents" }}><EditorPart><Result step={step} n={n} pieces={pieces} /></EditorPart></div>}
      {s.tab === "cfg" && (
        <div key={"cfg " + id} style={{ display: "contents" }}>
          <EditorPart><ErrorLine step={step} n={n} /></EditorPart>
          {parents.length > 0 && <p className="mu" id="stepInputs">{t("stepInputs", { names: parents.join(", ") })}</p>}
          <EditorPart><PlaceStep step={step} /></EditorPart>
          {Panel ? <EditorPart><Panel step={step} n={n} /></EditorPart> : null}
          <EditorPart><SourceOptions step={step} n={n} /></EditorPart>
          {["agg", "dd", "chk"].includes(n.t) ? <EditorPart><ColumnsBelow step={step} n={n} /></EditorPart> : null}
          {n.insert ? (
            <button id="applyInsertion" className="bt p" onClick={() => finishInsert(step)}>{t("beforeStep").replace("{name}", () => s.N[n.insert!.b]?.n || n.insert!.b)}</button>
          ) : null}
        </div>
      )}
      {s.tab === "cfg" && pieces}
    </>
  );
}
