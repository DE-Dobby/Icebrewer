// The Try search tab of a load step: the question, the answer, the pieces found,
// the kept questions and the command for an AI tool.
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { fill, t } from "../core/i18n";
import { can, useMe } from "../core/can";
import { readData, request } from "../core/server";
import type { PanelProps } from "../editor/registry";
import { useEditor } from "../editor/useEditor";
import { answers as checkAnswers } from "../steps/checks/state";
import { answering, loadAi, post, wanted, where } from "../ai/pick/state";
import { pick } from "../ai/pick/Pick";
import { redraw, state } from "../core/store";
import { AiTools } from "./AiTools";
import { keptAsk, keptFile, keptMake, keptRule } from "./kept";
import { blocks, marked, type Block, type Inline } from "./text";
import { drop, write } from "../core/kept-in-browser.ts";

type Answer =
  | { state: "writing" | "stopped" }
  | { state: "failed"; message: string }
  | { state: "shown"; got: any };
type Kept = { label: "keptSave" | "keptSaved" | "keptAlready"; disabled?: boolean; said?: string; bad?: boolean; file?: string; busy?: boolean };
type List = { error?: string; data?: any; more?: string[] } | null;

export function Search({ step: load, n }: PanelProps) {
  useEditor();
  useMe();
  const [found, setFound] = useState<{ question: string; hits: any[]; words: [string, boolean][] } | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const [open, setOpen] = useState<Set<number>>(new Set());
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [list, setList] = useState<List>(null);
  const hitsBox = useRef<HTMLDivElement>(null);
  const current = useRef<{ id: string; control: AbortController } | null>(null);
  const serial = useRef(0);
  // What each card's button says; kept beside React so a click reads it at once.
  const kept = useRef<Kept[]>([]);
  const [, setKeptVersion] = useState(0);
  const alive = useRef(true);

  const stop = () => {
    const mine = current.current;
    if (!mine) return;
    current.current = null;
    mine.control.abort();
    post("/answer_stop", { id: mine.id }).catch(() => {});
  };
  const keptChanged = () => alive.current && setKeptVersion((v) => v + 1);
  // Said on a card as soon as it is there, before anyone presses its button.
  const keptMark = async (question: string, hits: any[]) => {
    if (!can("kept_list")) return;
    let data: any;
    const cards = kept.current;
    // What is wrong with the list is said under the results.
    try { data = await keptAsk("kept_list", { file: keptFile(load), question }); }
    catch { return; }
    // Another search has put its own cards there.
    if (kept.current !== cards) return;
    const documents = new Set(data.kept.map((d: string) => d.normalize("NFC")));
    hits.forEach((h, i) => {
      const card = kept.current[i];
      // The one which was just saved here can still be taken back.
      if (h.path && card && card.file === undefined && documents.has(h.path.normalize("NFC")))
        Object.assign(card, { label: "keptAlready", disabled: true, said: "" });
    });
    keptChanged();
  };
  const listed = useRef(0);
  const keptList = async () => {
    if (!can("kept_list")) return;
    const mine = ++listed.current;
    let data: any, failed: string | undefined;
    try { data = await keptAsk("kept_list", { file: keptFile(load) }); }
    catch (e: any) { failed = e.message; }
    // An older answer may come last.
    if (!alive.current || mine !== listed.current) return;
    setList(failed === undefined ? { data } : { error: failed });
  };
  useEffect(() => {
    alive.current = true;
    addEventListener("pagehide", stop);
    if (can("ai")) loadAi().then(redraw, () => {});
    keptList();
    return () => {
      alive.current = false;
      removeEventListener("pagehide", stop);
      stop();
    };
  }, []);

  const writeAnswer = async (question: string, pieces: any[]) => {
    if (!can("answer") || !wanted() || !pieces.length) return;
    const mine = (current.current = { id: Math.random().toString(36).slice(2), control: new AbortController() });
    setAnswer({ state: "writing" });
    try {
      const got = await post("/answer", { id: mine.id, question, pieces, job: state.job, table: n.c[0][1] }, mine.control.signal);
      if (current.current === mine) setAnswer({ state: "shown", got });
    } catch (e: any) {
      if (current.current === mine) setAnswer({ state: "failed", message: e.message });
    } finally {
      if (current.current === mine) current.current = null;
    }
  };
  const search = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const question = (event.currentTarget.elements[0] as HTMLInputElement).value;
    const id = ++serial.current;
    stop();
    flushSync(() => {
      setAnswer(null);
      setFound(null);
      setStatus(t("running"));
      setSearching(true);
    });
    try {
      const response = await request("search", { table: n.c[0][1], query: question });
      const data = await readData(response);
      if (data.error) throw Error(data.error);
      if (!alive.current || id !== serial.current) return;
      kept.current = data.hits.map(() => ({ label: "keptSave" }));
      setOpen(new Set());
      setFound({ question, hits: data.hits, words: data.words });
      setStatus(data.hits.length ? null : t("empty"));
      keptMark(question, data.hits);
      writeAnswer(question, data.hits);
    } catch (e: any) {
      if (alive.current && id === serial.current) setStatus(e.message);
    } finally {
      if (alive.current) setSearching(false);
    }
  };

  const keep = async (i: number) => {
    const card = kept.current[i], hit = found!.hits[i];
    // Not disabled while it works, which would drop the focus.
    if (card.busy || card.disabled) return;
    card.busy = true;
    card.bad = false;
    keptChanged();
    try {
      const file = card.file ?? keptFile(load);
      const data = await keptAsk(card.file === undefined ? "keep" : "keep_undo", { question: found!.question, document: hit.path, file });
      const values = { file: data.file };
      // After another search the cards are not those of this question.
      const still = kept.current[i] === card;
      if (data.state === "saved") {
        Object.assign(card, { file, label: "keptSaved", said: fill(t("keptSavedIn"), values) });
        if (still) keptMark(found!.question, found!.hits);
      } else if (data.state === "already") Object.assign(card, { label: "keptAlready", disabled: true, said: "" });
      else {
        Object.assign(card, { file: undefined, label: "keptSave", said: fill(t("keptRemovedFrom"), values) });
        // Another piece of the same document said that it was there already.
        if (still) kept.current.forEach((other, j) => {
          if (other.disabled && found!.hits[j].path === hit.path) Object.assign(other, { disabled: false, label: "keptSave" });
        });
      }
      // What was tried before does not have this question.
      for (const key of [...checkAnswers.keys()]) if (key.startsWith('["search"')) checkAnswers.delete(key);
      keptList();
    } catch (e: any) {
      Object.assign(card, { bad: true, said: e.message });
    } finally {
      card.busy = false;
      keptChanged();
    }
  };

  // The dialog reads which AI there is before it opens, and may be closed with
  // nothing saved: the tab shows what was read either way.
  const choose = () => pick(redraw).then(redraw);
  const on = can("answer") && wanted();
  // Without an AI only who may connect one is offered answers.
  const asks = can("answer") && (!!answering.ai || (can("ai_models") && can("ai")));
  const sources = answer?.state === "shown" && !!answer.got.found;
  return (
    <>
      {asks && <div>
        <div className="ansSeg" role="group" aria-label={t("ansMode")}>
          <button type="button" data-mode="answer" aria-pressed={on}
            onClick={() => {
              if (!answering.ai) return void choose();
              drop("localStorage", "answers");
              loadAi().then(redraw, () => {});
              flushSync(() => setKeptVersion((v) => v + 1));
            }}>
            {t("ansWithAnswer")}
          </button>
          <button type="button" data-mode="text" aria-pressed={!on}
            onClick={() => {
              write("localStorage", "answers", "off");
              stop();
              setAnswer(null);
              setKeptVersion((v) => v + 1);
            }}>
            {t("ansTextOnly")}
          </button>
        </div>
        <p className="ansAt" hidden={!on}>
          <span>{on ? where(answering.ai!) : ""}</span>
          {can("ai_models") && can("ai") && <button type="button" className="tx" onClick={choose}>{t("ansChange")}</button>}
        </p>
      </div>}
      <form id="searchForm" onSubmit={search}>
        <input required aria-label={t("searchQuery")} placeholder={t("searchQuery")} />
        <button className="bt p" disabled={searching}>{t(on ? "ansAskButton" : "findText")}</button>
      </form>
      {answer && <AnswerBox answer={answer} hits={hitsBox} stop={() => { stop(); setAnswer({ state: "stopped" }); }} />}
      <p className="mu" id="hitsHint" hidden={!found?.hits.length}>{t(sources ? "ansSources" : "distanceHint")}</p>
      <div id="hits" aria-live="polite" ref={hitsBox}>
        {status ?? found?.hits.map((h, i) => {
          const source = [h.path, ...(h.heading ? h.heading.split(" > ") : []),
            h.page == null ? null : fill(/\.pptx$/i.test(h.path) ? t("searchSlide") : t("searchPage"), { page: h.page })]
            .filter(Boolean).join(" › ");
          const card = kept.current[i];
          return (
            <div key={serial.current + ":" + i} className="hit" data-n={i + 1}>
              <b>{i + 1}</b>
              <div>
                <small>{source}</small>
                <button type="button" className="hitText" aria-expanded={open.has(i)}
                  onClick={() => setOpen((old) => { const next = new Set(old); if (!next.delete(i)) next.add(i); return next; })}>
                  {marked(h.text, found.words).map((part, j) => (part.mark ? <mark key={j}>{part.text}</mark> : part.text))}
                </button>
                <div className="hitFoot">
                  {h.places && <span>{fill(t("searchMeaning"), { place: h.places.meaning })}</span>}
                  {h.places?.words ? <span>{fill(t("searchWords"), { place: h.places.words })}</span> : null}
                  {h.path && can("keep") && (
                    <button type="button" className="bt keepRight" aria-disabled={card.disabled || undefined}
                      data-document={h.path} data-saved={card.file === undefined ? undefined : "1"} onClick={() => keep(i)}>
                      {t(card.label)}
                    </button>
                  )}
                </div>
                <p className={card.bad ? "hitSaid bad" : "hitSaid"} role="status">{card.said || ""}</p>
              </div>
            </div>
          );
        })}
      </div>
      {can("kept_list") && <KeptList load={load} list={list} more={(message) => setList((old) => ({ ...old, more: [...(old?.more ?? []), message] }))} />}
      <AiTools step={load} n={n} />
    </>
  );
}

// Under the results: the list, and one button which makes a check of it.
function KeptList({ load, list, more }: { load: string; list: List; more: (message: string) => void }) {
  const [making, setMaking] = useState(false);
  if (!list) return null;
  const data = list.data;
  return (
    <div id="keptList">
      {list.error ? <p className="bad">{list.error}</p> : data.questions > 0 && (
        <>
          <p className="">{fill(t("keptList"), { file: data.file, n: data.questions })}</p>
          {keptRule(load) ? <p className="mu">{t("keptListChecked")}</p> : (
            <>
              <p className="mu">{t("keptMakeHint")}</p>
              {can("eval") && <button type="button" className="bt" id="keptMake" aria-disabled={making || undefined}
                onClick={async () => {
                  if (making) return;
                  setMaking(true);
                  try { await keptMake(load, data.file); }
                  catch (e: any) { more(e.message); }
                  // Also where nothing was made, as after a preview started meanwhile.
                  finally { setMaking(false); }
                }}>
                {t("keptMake")}
              </button>}
            </>
          )}
          {list.more?.map((message, i) => <p key={i} className="bad">{message}</p>)}
        </>
      )}
    </div>
  );
}

function AnswerBox({ answer, hits, stop }: { answer: Answer; hits: React.RefObject<HTMLDivElement | null>; stop: () => void }) {
  const show = (number: string) => {
    const target = hits.current?.querySelector<HTMLElement>(`.hit[data-n="${Number(number)}"]`);
    if (!target) return;
    target.tabIndex = -1;
    target.scrollIntoView({ block: "nearest", behavior: "smooth" });
    target.focus({ preventScroll: true });
  };
  const parts = (list: Inline[]): React.ReactNode => list.map((part, i) =>
    typeof part === "string" ? part
      : "code" in part ? <code key={i}>{part.code}</code>
      : "strong" in part ? <strong key={i}>{parts(part.strong)}</strong>
      : <button key={i} type="button" className="ansMark" aria-label={fill(t("ansSource"), { n: part.source })} onClick={() => show(part.source)}>{part.source}</button>);
  const block = (b: Block, i: number) => {
    if (b.kind === "p") return <p key={i}>{parts(b.parts)}</p>;
    if (b.kind === "pre") return <pre key={i}><code>{b.code}</code></pre>;
    const items = b.items.map((item, j) => <li key={j} value={item.value}>{parts(item.parts)}</li>);
    return b.kind === "ul" ? <ul key={i}>{items}</ul> : <ol key={i}>{items}</ol>;
  };
  const got = answer.state === "shown" ? answer.got : null;
  const none = answer.state === "failed" || (got && !got.found);
  return (
    <section className="ansBox" aria-live="polite" data-none={none ? "" : undefined}>
      {answer.state === "writing" && (
        <>
          <p>{t("ansWriting")}</p>
          <small>{t("ansFirstTime")}</small>
          <button type="button" className="bt" onClick={stop}>{t("ansStop")}</button>
        </>
      )}
      {answer.state === "stopped" && <p>{t("ansStopped")}</p>}
      {answer.state === "failed" && <p>{answer.message}</p>}
      {got && (
        <>
          {got.found ? blocks(got.answer).map(block) : <p>{t("answerNone")}</p>}
          {got.found && !got.used.length && <small>{t("answerUnsourced")}</small>}
          {got.read < got.pieces.length && <small>{fill(t("answerRead"), { read: got.read, n: got.pieces.length })}</small>}
        </>
      )}
    </section>
  );
}
