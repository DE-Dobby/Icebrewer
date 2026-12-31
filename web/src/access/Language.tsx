// The two languages, each named in its own. On the sign-in page, in the menu of
// one's account and on the connections page.
import { lang, t } from "../core/i18n.ts";
import { hasUnsaved } from "../core/unsaved.ts";
import "./language.css";

// Their names are sentences of the server, so that no built page holds them.
const LANGUAGES = [["ko", "languageKo"], ["en", "languageEn"]] as const;

function choose(next: string) {
  // A page with unsaved work keeps it first and then changes by itself.
  const own = (window as { icebrewerSwitchLanguage?: (next: string) => unknown }).icebrewerSwitchLanguage;
  if (own) return void own(next);
  if (hasUnsaved() && !confirm(t("acLoseUnsaved"))) return;
  reloadIn(next);
}

const keep = (value: string) => void (document.cookie = `lang=${value}; Path=/; Max-Age=31536000; SameSite=Strict`);

/** Load the page anew in another language. A page may still ask the browser to
 * stay, and then the language stays too. */
function reloadIn(next: string) {
  const carry = () => keep(next);
  addEventListener("pagehide", carry, { once: true });
  carry();
  location.reload();
  // The browser's question stops the timers, so this comes after its answer. A
  // page which does leave says the new language once more as it goes.
  setTimeout(() => {
    keep(lang());
    // Another leaving, after a "stay", is not this change of language.
    addEventListener("beforeunload", () => removeEventListener("pagehide", carry), { once: true });
  }, 1000);
}

export function LanguageChoice({ id }: { id?: string }) {
  const now = lang();
  return (
    <div id={id} className="acSeg acLang" role="group" aria-label={t("languageLabel")}>
      {LANGUAGES.map(([code, name]) => (
        <button key={code} type="button" lang={code} aria-pressed={now === code} onClick={() => now !== code && choose(code)}>
          {t(name)}
        </button>
      ))}
    </div>
  );
}
