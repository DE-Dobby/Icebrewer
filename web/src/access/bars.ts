// What the account menu's script says over a page: that the person is signed
// out, or that the role no longer allows the screen. Both leave what was typed.
import { t } from "../core/i18n.ts";

/** The page stays, with what was typed, and says where to sign in again. */
function signedOut() {
  if (document.getElementById("signedOut")) return;
  const bar = document.createElement("div");
  bar.id = "signedOut";
  bar.setAttribute("role", "alert");
  bar.style.cssText =
    "position:fixed;z-index:60;left:50%;bottom:16px;transform:translateX(-50%);display:flex;gap:14px;align-items:center;" +
    "max-width:calc(100% - 32px);padding:12px 18px;border-radius:12px;background:#241c17;color:#fff;box-shadow:0 10px 30px #4a2a1455";
  const words = document.createElement("span");
  words.textContent = t("signedOut");
  const link = document.createElement("a");
  link.href = "/login";
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = t("signInAgain");
  link.style.cssText = "color:#ffb48f;font-weight:700;white-space:nowrap";
  bar.append(words, link);
  // A dialog on top would hide a bar behind it.
  (document.querySelector("dialog:modal") ?? document.body).append(bar);
  sayOnce(bar);
}

/** A page says why something failed where it was asked for, which here is what
 * the bar says already. Such a line is hidden for as long as the bar stands. */
function sayOnce(bar: HTMLElement) {
  const sentence = t("signedOut");
  const look = () => {
    for (const told of document.querySelectorAll("[data-told]")) told.removeAttribute("data-told");
    if (!bar.isConnected) return watch.disconnect();
    const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
      const at = texts.currentNode.parentElement!;
      if (bar.contains(at) || !texts.currentNode.textContent!.endsWith(sentence)) continue;
      // Nothing else may stand in it but a button to try again: each of its lines ends with the sentence.
      const own = [...at.childNodes].map((node) => (node.nodeType === Node.TEXT_NODE ? node.textContent : "")).join("").trim();
      if ([...at.children].every((child) => child.tagName === "BUTTON") && own.split("\n").every((line) => line.endsWith(sentence)))
        at.setAttribute("data-told", "");
    }
  };
  const watch = new MutationObserver(look);
  watch.observe(document.body, { subtree: true, childList: true, characterData: true });
  look();
}

type Field = HTMLInputElement | HTMLTextAreaElement;
const typed = new Set<Field>();

/** A screen which a changed role no longer allows is asked of the server again
 * (ui/rail.ts), which would drop what somebody typed there. Then the page stays,
 * shows the text to copy and waits for the press. Passwords are not kept. */
function keeps() {
  const text = [...typed].filter((field) => field.isConnected && field.value.trim()).map((field) => field.value);
  if (!text.length) return false;
  if (document.getElementById("roleLost")) return true;
  const bar = document.createElement("div");
  bar.id = "roleLost";
  bar.setAttribute("role", "alert");
  const words = document.createElement("p");
  words.textContent = t("roleLost");
  const kept = document.createElement("textarea");
  kept.readOnly = true;
  kept.value = text.join("\n");
  const reload = document.createElement("button");
  reload.type = "button";
  reload.className = "bt p";
  reload.textContent = t("reloadPage");
  reload.onclick = () => location.reload();
  bar.append(words, kept, reload);
  // A dialog on top would hide a bar behind it.
  (document.querySelector("dialog:modal") ?? document.body).append(bar);
  return true;
}

export function bars() {
  (window as { icebrewerSignedOut?: () => void }).icebrewerSignedOut = signedOut;
  document.addEventListener("input", (e) => {
    const field = e.target as Element;
    if (field.matches("textarea, input:not([type=password], [type=search], [type=checkbox], [type=radio], [type=file])"))
      typed.add(field as Field);
  }, true);
  (window as { icebrewerKeeps?: () => boolean }).icebrewerKeeps = keeps;
}
