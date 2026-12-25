import { useEffect, useState } from "react";
import { fill, t } from "../../core/i18n";
import { onStale } from "../../core/server";
import type { PartsApi } from "./api";
import { fileName, listFiles, type Choice, type Parts } from "./model";

export type Stopped = { file: string; parts: string[] };
type Props = {
  api: PartsApi;
  num: (n: number) => string;
  /** The path as it stands in the step; another path names other files. */
  pattern: string;
  parts: Parts | undefined;
  stopped: Stopped | null;
  choose: (path: string) => void;
  forget: (path: string) => void;
};

function summary(choice: Choice, num: (n: number) => string) {
  if (choice.box) return t("ptInBox");
  if (choice.pages) return fill(t("ptPagesChosen"), { n: num(Object.keys(choice.pages).length) });
  if (choice.blocks) return fill(t("ptBlocksChosen"), { n: num(choice.blocks.length) });
  if (choice.slides) return fill(t("ptSlidesChosen"), { n: num(Object.keys(choice.slides).length) });
  return fill(t("ptPartsChosen"), { n: num(choice.parts!.length) });
}

/** The list in the settings of a file step which reads documents. */
export function PartsSection({ api, num, pattern, parts, stopped, choose, forget }: Props) {
  const [found, setFound] = useState<{ files?: string[]; failed?: string }>({});
  const [shown, setShown] = useState(30);
  const [again, setAgain] = useState(0);
  // The old page read a list it could not get again when it drew the panel again.
  const failed = found.failed !== undefined;
  useEffect(() => (failed ? onStale(() => setAgain((n) => n + 1)) : undefined), [failed]);
  useEffect(() => {
    let gone = false;
    api.files(pattern).then(
      (files) => {
        if (gone) return;
        setFound({ files });
        setShown(30);
      },
      (error) => void (gone || setFound({ failed: error.message })),
    );
    return () => void (gone = true);
  }, [pattern, again]);
  const chosen = parts || {};
  const files = found.files;
  const all = files ? listFiles(files, chosen) : [];
  const stop = stopped && parts?.[stopped.file] ? stopped : null;
  return (
    <div className="sf ptSection" hidden={!!files && !all.length}>
      <p className="sfHead">{t("ptHead")}</p>
      <p className="sfNote">{t("ptIntro")}</p>
      {stop ? (
        <div className="ptStop" role="alert">
          {stop.parts.map((part, i) => <b key={i}>{fill(t("ptStopped"), { file: fileName(stop.file), part })}</b>)}
          <span>{t("ptStopKept")}</span>
          <button type="button" onClick={() => choose(stop.file)}>{t("ptAgain")}</button>
        </div>
      ) : null}
      <div className="ptList">
        {found.failed !== undefined ? <p className="ptWarn">{found.failed}</p> : null}
        {all.slice(0, shown).map((path) => {
          const gone = !files!.includes(path), choice = chosen[path];
          return (
            <div className="ptRow" key={path}>
              <span>
                <b title={path}>{fileName(path)}</b>
                <small>{gone ? t("ptGone") : choice ? summary(choice, num) : ""}</small>
              </span>
              <span className={"ptChip" + (gone ? " bad" : choice ? " some" : "")}>
                {gone ? t("ptNoFile") : choice ? t("ptSome") : t("ptWhole")}
              </span>
              {gone ? (
                <button type="button" onClick={() => forget(path)}>{t("ptForget")}</button>
              ) : (
                <button type="button" aria-label={t("ptChoose") + " " + fileName(path)} onClick={() => choose(path)}>{t("ptChoose")}</button>
              )}
            </div>
          );
        })}
        {all.length > shown ? (
          <button type="button" onClick={() => setShown(shown + 200)}>{fill(t("ptMore"), { n: num(all.length - shown) })}</button>
        ) : null}
      </div>
    </div>
  );
}
