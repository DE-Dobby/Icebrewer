// The AI screens of the editor, in two places of the page: over the flow, and
// beside and under it. A part of its own (pages/editor-ai.tsx).
import { useEffect, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { t } from "../core/i18n.ts";
import { getVersion as graphVersion, on, state, subscribe as graph } from "../core/store.ts";
import { setWaiting } from "../editor/ai.tsx";
import { AI_SIDE, openSide, sideChosen, useSide } from "../editor/side.ts";
import { askWhy, connect, getVersion, hideSend, jobName, leaving, loadSources, loadTalk, lookUnproven, numberOf, s, follow, subscribe, view } from "./session.ts";
import { Flow } from "./Flow.tsx";
import { Proof, Result, SendView } from "./Review.tsx";
import { StartScreen, SuggestScreen } from "./Screens.tsx";
import { Talk } from "./Talk.tsx";
import { said } from "./words.ts";

const useAi = () => {
  useSyncExternalStore(subscribe, getVersion);
  useSyncExternalStore(graph, graphVersion);
};

const running = () => !!state.liveRun || state.localRun || !!state.gone || !!state.unopened;

/** The draft which the canvas shows now: only while its talk is beside it. */
function useShown() {
  const side = useSide();
  return side === "ai" && s.view && !running() ? s.drafts.get(s.view) ?? null : null;
}

/** "실패 이유 묻기" on the page of a run leads here with its question. */
let asked = new URLSearchParams(location.search).get("ai") === "why";
function leadsHere() {
  if (!asked || s.model === undefined || s.job === null || !state.baseline) return;
  asked = false;
  const address = new URL(location.href);
  address.searchParams.delete("ai");
  history.replaceState(history.state, "", address);
  openSide("ai");
  // Answered by code, so an AI need not be set.
  void askWhy();
}

export function Over({ hold }: { hold: (on: boolean) => void }) {
  useAi();
  const executing = !!state.liveRun || state.localRun;
  const shown = useShown();
  const reviewing = !!shown;
  const empty = !Object.keys(state.N).length;
  useEffect(() => {
    if (s.model === undefined) void connect();
    addEventListener("pagehide", leaving);
    const off = follow();
    return () => {
      removeEventListener("pagehide", leaving);
      off();
    };
  }, []);
  // With the talk closed, the button says that a request runs or a draft waits.
  const waits = s.phase === "waiting" ? "busy" : s.draft && !s.turns.find((x) => x.id === s.id)?.applied ? "draft" : null;
  useEffect(() => setWaiting(waits), [waits]);
  const file = jobName();
  useEffect(() => {
    if (!executing) void lookUnproven();
  }, [executing, file]);
  useEffect(() => {
    if (state.baseline) void loadTalk();
  }, [file, !!state.baseline]);
  useEffect(leadsHere);
  // A new job starts from what the project has, and from a sentence in the talk.
  useEffect(() => {
    if (!empty) return;
    if (s.model && !s.sources) void loadSources();
    if (s.model && state.baseline && !sideChosen()) openSide("ai");
  }, [empty, !!s.model, !!state.baseline]);
  useEffect(() => {
    hold(reviewing);
    const covered = [document.getElementById("vw"), document.getElementById("lbs")];
    for (const element of covered) if (element) element.inert = reviewing || (empty && !!s.suggestions);
    return () => { hold(false); for (const element of covered) if (element) element.inert = false; };
  }, [reviewing, empty, !!s.suggestions]);
  const unproven = s.unproven && !reviewing && <div id="aiUnproven" role="status">{t("aiUnprovenJob")}</div>;
  if (running()) return unproven || null;
  const chip = reviewing && document.querySelector(".top .identity");
  const starting = empty && !!s.model && !reviewing;
  const n = numberOf(s.view) ?? 1;
  const viewing = reviewing && said("talkViewing", { n });
  // In the bar it is short: the banner over the flow says the rest.
  const tag = reviewing && said(s.turns.find((x) => x.id === s.view)?.applied ? "talkTagApplied" : "talkTag", { n });
  return (
    <>
      {shown && <Flow draft={shown.draft} repair={shown.mode === "repair" ? shown.draft.evidence?.failed.step ?? null : null} />}
      {viewing && (
        <div className="aiViewing">
          <span>{viewing}</span>
          <button type="button" className="aiLink" onClick={() => view(null)}>{t("talkNow")}</button>
        </div>
      )}
      {unproven}
      {starting && (s.suggestions ? <SuggestScreen /> : <StartScreen />)}
      {chip && createPortal(<span className="aiTag draft">{tag}</span>, chip)}
      {s.preview && <SendView shut={hideSend} />}
    </>
  );
}

/** The rows of the shown draft under the canvas, and the talk at the right. */
export function Below() {
  useAi();
  const side = useSide(), shown = useShown();
  if (running()) return null;
  return (
    <>
      {shown && (
        <section id="aiRows" aria-label={t("talkRows")}>
          {shown.mode === "repair" && shown.draft.evidence ? <Proof draft={shown.draft} /> : <Result key={s.view} draft={shown.draft} />}
        </section>
      )}
      {side === "ai" && createPortal(<Talk />, document.getElementById(AI_SIDE)!)}
    </>
  );
}
