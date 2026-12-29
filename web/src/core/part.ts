// The one way in which a page fetches a part of itself when it is first needed:
// called slow after a while, given up later, and another try asks anew. A page
// without a place of its own for that shows a small window (partAsked).
import { t } from "./i18n.ts";

/** When a part which has not come is called slow, and when it is given up. */
export const SLOW = 4000, LOST = 30000;

/** A part built for another page does not run: it only says so on the window. */
export const partUpdated = () => !!(window as { icebrewerUpdated?: boolean }).icebrewerUpdated;

/** The part of /part/``file``.js, which leaves itself on the window as ``name``. */
export function partOf<Part>(file: string, name: string) {
  let part: Part | undefined;
  let coming: { got: Promise<Part>; stop: AbortController } | undefined;

  // Fetched rather than named in a script tag, so that a late answer of a try
  // which was given up is thrown away: the part must not run twice.
  async function fetchPart(signal: AbortSignal) {
    const answer = await fetch("/part/" + file + ".js", { signal });
    // A server which has no such part is of another version than this page.
    if (answer.status === 404) (window as { icebrewerUpdated?: boolean }).icebrewerUpdated = true;
    if (!answer.ok) throw new Error(String(answer.status));
    const text = await answer.text();
    if (signal.aborted) throw signal.reason;
    const script = document.createElement("script");
    // The page's policy runs only what carries the nonce of this answer.
    script.nonce = document.querySelector<HTMLScriptElement>("script[nonce]")!.nonce;
    script.textContent = text;
    document.body.append(script);
    script.remove();
    const found = (window as unknown as Record<string, Part | undefined>)[name];
    if (!found) throw new Error("The part did not run");
    return (part = found);
  }

  /** The part on its way, or a new try where none is or ``again`` is asked. */
  function load(again = false) {
    if (part) return Promise.resolve(part);
    if (again) coming?.stop.abort();
    if (!coming || coming.stop.signal.aborted) {
      const stop = new AbortController();
      const lost = setTimeout(() => stop.abort(), LOST);
      const got = fetchPart(stop.signal).finally(() => clearTimeout(lost));
      // A failed try is forgotten, so the next press asks again.
      got.catch(() => stop.abort());
      coming = { got, stop };
    }
    return coming.got;
  }

  return { here: () => part, load };
}

/** The part, with a window which says that it is slow or has failed, offers
 * another try and can be closed, which fails what was asked for. A caller which
 * says a failure itself names it in ``lost``: the window then goes at once. */
export function partAsked<Part>({ load }: { load: (again?: boolean) => Promise<Part> }, lost?: () => Error) {
  return new Promise<Part>((ready, failed) => {
    let box: HTMLDialogElement | undefined, slow: ReturnType<typeof setTimeout>, tried = 0, over = false;
    const said = document.createElement("p"), retry = document.createElement("button");
    function end() {
      over = true;
      clearTimeout(slow);
      box?.close();
      box?.remove();
    }
    function say(key: "codeLoading" | "codeLoadSlow" | "codeLoadFailed" | "partUpdated") {
      said.textContent = t(key);
      retry.hidden = key === "codeLoading" || key === "partUpdated";
      if (box) return;
      box = document.createElement("dialog");
      box.id = "partLater";
      said.setAttribute("role", "status");
      const close = document.createElement("button");
      retry.type = close.type = "button";
      retry.className = close.className = "bt";
      retry.textContent = t("codeLoadAgain");
      close.textContent = t("close");
      retry.onclick = () => go(true);
      box.onclose = () => {
        if (over) return;
        end();
        failed(Error(t(partUpdated() ? "partUpdated" : "codeLoadFailed")));
      };
      close.onclick = () => box!.close();
      box.append(said, retry, " ", close);
      document.body.append(box);
      box.showModal();
    }
    function go(again: boolean) {
      const number = ++tried;
      clearTimeout(slow);
      slow = setTimeout(() => say("codeLoadSlow"), SLOW);
      if (box) say("codeLoading");
      load(again).then(
        part => { if (!over && number === tried) { end(); ready(part); } },
        () => {
          if (over || number !== tried) return;
          clearTimeout(slow);
          if (!lost) return say(partUpdated() ? "partUpdated" : "codeLoadFailed");
          end();
          failed(lost());
        },
      );
    }
    go(false);
  });
}
