// Why a request ended without a usable draft: what happened, whose limit it is,
// what was tried, and what to do now.
import { t } from "../core/i18n.ts";
import { offered } from "./may.ts";
import { act } from "./session.ts";
import type { Why as Found } from "./types.ts";
import type { Turn } from "./talk.ts";

function Answer({ text, mark }: { text: string; mark: number[] }) {
  return (
    <details className="aiAnswer">
      <summary>{t("aiWhyAnswer")}</summary>
      <pre tabIndex={0}>{text.split("\n").map((line, i) => (mark.includes(i) ? <mark key={i}>{line + "\n"}</mark> : line + "\n"))}</pre>
    </details>
  );
}

export function Actions({ why, at }: { why: Found; at: Turn }) {
  return (
    <div className="aiWhyDo">
      {/* Asked again only where there is a sentence to ask. */}
      {why.actions.filter((a) => offered(a) && (a.kind !== "again" || !!at.asked)).map((a, i) => <button key={i} type="button" className={"bt" + (i || a.kind === "choice" ? "" : " p")} data-do={a.kind} title={a.text} onClick={() => act(a, at)}>{a.label}</button>)}
    </div>
  );
}

/** Below the sentence of what happened, which its caller shows. */
export function Why({ why, at }: { why: Found; at: Turn }) {
  // Each sentence once: what is said above, or by an earlier try, is not said again.
  const said = new Set([why.what]);
  const tries = why.tries.map((x) => {
    const reason = said.has(x.reason) ? "" : x.reason;
    said.add(x.reason);
    return { ...x, reason };
  }).filter((x) => x.reason || x.answer);
  return (
    <div className="aiWhy">
      <p className="aiWhose" data-whose={why.whose}>{why.whose_text}</p>
      {!!tries.length && (
        <ol className="aiTries" aria-label={t("aiWhyTried")}>
          {tries.map((x) => (
            <li key={x.n} value={x.n}>
              {x.reason && <span>{x.reason}</span>}
              {x.answer && <Answer text={x.answer} mark={x.mark ?? []} />}
            </li>
          ))}
        </ol>
      )}
      {why.guide.length === 1 ? <p>{why.guide[0]}</p>
        : !!why.guide.length && <ol className="aiGuide">{why.guide.map((line, i) => <li key={i}>{line}</li>)}</ol>}
      <Actions why={why} at={at} />
    </div>
  );
}
