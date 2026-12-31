// The YAML of the job beside its flow, as it would be saved. Read only. The
// server writes it, as it writes the file, after every edit.
import { useEffect, useRef, useState } from "react";
import { t } from "../core/i18n";
import { editorRead } from "../core/server";
import type { YamlProps } from "../editor/YamlView";

interface Answer {
  text?: string;
  /** The lines of each step, first and last, by where the file names it. */
  lines?: Record<string, [number, number]>;
  error?: string;
  /** How many secret values the text holds a mark for. */
  hidden?: number;
  /** The edit this is the text of. */
  of?: string;
}

/** Edits which follow each other at once are asked about once. */
const PAUSE = 120;
const RETRY = 2000;

export function YamlPanel({ file, signature, request, marked, onChoose }: YamlProps) {
  const [shown, setShown] = useState<Answer>({});
  const [copied, setCopied] = useState(false);
  // Goes up to ask again about the same edit.
  const [tries, setTries] = useState(0);
  const body = useRef<HTMLDivElement>(null), ask = useRef(request);
  ask.current = request;
  useEffect(() => {
    let late = false, again = 0;
    const wait = setTimeout(() => {
      editorRead<Answer>("yaml", ask.current())
        .catch((e): Answer => {
          // A request which did not arrive is asked again by itself.
          if (e.name === "TypeError" && !late) again = window.setTimeout(() => setTries((n) => n + 1), RETRY);
          return { error: e.message };
        })
        // What was last written stays under the reason why it cannot be now.
        .then((answer) => !late && setShown((before) => (answer.error ? { ...before, error: answer.error } : { ...answer, of: signature })));
    }, PAUSE);
    return () => {
      late = true;
      clearTimeout(wait);
      clearTimeout(again);
    };
  }, [signature, tries]);
  const [first, last] = (marked && shown.lines?.[marked]) || [0, -1];
  useEffect(() => {
    // Its end and then its start: all of a block is shown, and one which is
    // higher than the panel starts at the top.
    const on = body.current?.querySelectorAll(".on");
    on?.[on.length - 1]?.scrollIntoView({ block: "nearest" });
    on?.[0]?.scrollIntoView({ block: "nearest" });
  }, [marked, shown.text]);
  useEffect(() => setCopied(false), [shown.text]);
  const hidden = shown.hidden ?? 0;
  const places = Object.entries(shown.lines ?? {});
  /** The step a line is of: a check stands inside its table, so the shortest wins. */
  const placeOf = (line: number) =>
    places.filter(([, [a, b]]) => line >= a && line <= b).sort(([, [a, b]], [, [c, d]]) => b - a - (d - c))[0]?.[0];
  const choose = (place: string | undefined) => {
    // Text which is being selected for a copy is left alone.
    if (place && !window.getSelection()?.toString()) onChoose(place);
  };
  return (
    <section id="yaml" aria-label="YAML">
      <header>
        <b title={file}>{file}</b>
        <span className="mu">{t("yamlReadOnly")}</span>
        <button type="button" className="bt" id="yamlCopy" disabled={shown.of !== signature || !!shown.error}
          onClick={() => void navigator.clipboard.writeText(shown.text!).then(() => setCopied(true))}>
          {!copied ? t("aiCopy") : !hidden ? t("aiCopied") : hidden === 1 ? t("yamlCopiedOne") : t("yamlCopied").replace("{n}", String(hidden))}
        </button>
      </header>
      {hidden ? <p className="yamlNote mu">{hidden === 1 ? t("yamlHiddenOne") : t("yamlHidden").replace("{n}", String(hidden))}</p> : null}
      {shown.error ? (
        <p className="error" role="alert">
          {shown.error} <button type="button" className="bt" id="yamlAgain" onClick={() => setTries((n) => n + 1)}>{t("yamlAgain")}</button>
        </p>
      ) : null}
      <div className={"yamlText" + (shown.error ? " old" : "")} ref={body} tabIndex={0}>
        {shown.text?.replace(/\n$/, "").split("\n").map((line, i) => {
          const place = placeOf(i + 1);
          // The first line of each step is reached with Tab and pressed with Enter.
          const head = !!place && shown.lines![place][0] === i + 1;
          return (
            <div key={i} className={[i >= first - 1 && i < last && "on", place && "step"].filter(Boolean).join(" ") || undefined}
              role={head ? "button" : undefined} tabIndex={head ? 0 : undefined} onClick={() => choose(place)}
              onKeyDown={head ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onChoose(place!); } } : undefined}>
              {line || " "}
            </div>
          );
        })}
      </div>
    </section>
  );
}
