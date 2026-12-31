// A part of the page which is fetched when it is first needed, and what stands
// in its place until then.
import { useEffect, useState } from "react";
import { t } from "../core/i18n.ts";
import { partOf, partUpdated, SLOW } from "../core/part.ts";

/** The part of /part/``file``.js, which leaves itself on the window as ``name``. */
export function fetched<Part>(file: string, name: string) {
  const { here, load } = partOf<Part>(file, name);

  /** The part once it is here, and until then what to show of it. */
  function useFetched() {
    const [tried, setTried] = useState(0);
    const [said, setSaid] = useState<"codeLoading" | "codeLoadSlow" | "codeLoadFailed" | "partUpdated">("codeLoading");
    const [, setCame] = useState(false);
    useEffect(() => {
      if (here()) return;
      let mine = true;
      setSaid("codeLoading");
      const slow = setTimeout(() => setSaid("codeLoadSlow"), SLOW);
      load(tried > 0).then(
        () => mine && setCame(true),
        () => { if (mine) { clearTimeout(slow); setSaid(partUpdated() ? "partUpdated" : "codeLoadFailed"); } },
      );
      return () => { mine = false; clearTimeout(slow); };
    }, [tried]);
    const waiting = (
      <div className="codeLater" role="status">
        <p>{t(said)}</p>
        {said !== "codeLoading" && said !== "partUpdated" && <button type="button" className="bt" onClick={() => setTried(tried + 1)}>{t("codeLoadAgain")}</button>}
      </div>
    );
    return { part: here(), waiting };
  }
  return Object.assign(useFetched, { load });
}
