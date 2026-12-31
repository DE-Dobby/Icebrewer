// The person on the rail of every page: the admin screens where their role has
// them, and the menu of their own account. Without sign-in nothing is added.
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { mayOpen, me, useMe } from "../core/can.ts";
import { t } from "../core/i18n.ts";
import { ask, signOut, useAction } from "./api.ts";
import { Icon } from "./icons.tsx";
import { LanguageChoice } from "./Language.tsx";
import { bars } from "./bars.ts";
import { Avatar } from "./parts.tsx";
import { roleName } from "./words.ts";
import "./menu.css";

/** What the browser keeps of this person's work is not for the next one. */
function forget() {
  for (const area of ["localStorage", "sessionStorage"] as const)
    try {
      globalThis[area].clear();
    } catch {
      // Blocked storage holds nothing.
    }
}

function Password({ done }: { done: () => void }) {
  const [current, setCurrent] = useState("");
  const [first, setFirst] = useState("");
  const [again, setAgain] = useState("");
  const action = useAction();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if ([...first].length < 12) return action.setError(t("acPasswordShort"));
    if (first !== again) return action.setError(t("acPasswordsDiffer"));
    action.run(() => ask("password", { current, new: first }), done);
  };
  return (
    <form onSubmit={submit}>
      <label>{t("acCurrentPassword")}<input type="password" autoComplete="current-password" required autoFocus value={current} onChange={(e) => setCurrent(e.target.value)} /></label>
      <label>{t("acNewPassword")}<input type="password" autoComplete="new-password" required value={first} onChange={(e) => setFirst(e.target.value)} /></label>
      <label>{t("acAgain")}<input type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} /></label>
      <button className="bt p wide" disabled={action.busy}>{t("acChangePassword")}</button>
      <p className="acError" role="alert">{action.error}</p>
    </form>
  );
}

function LinkCompany() {
  const [password, setPassword] = useState("");
  const action = useAction();
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        action.run(() => ask<{ url: string }>("link_company", { password }), ({ url }) => location.assign(url));
      }}
    >
      <p>{t("acLinkCompanyAsk")}</p>
      <label>{t("acPassword")}<input type="password" autoComplete="current-password" required autoFocus value={password} onChange={(e) => setPassword(e.target.value)} /></label>
      <button className="bt p wide" disabled={action.busy}>{t("acContinue")}</button>
      <p className="acError" role="alert">{action.error}</p>
    </form>
  );
}

function Menu({ close }: { close: () => void }) {
  const person = useMe()!;
  const dialog = useRef<HTMLDialogElement>(null);
  const [part, setPart] = useState<"password" | "company" | null>(null);
  const [company, setCompany] = useState(false);
  const [said, setSaid] = useState("");
  const action = useAction();
  useEffect(() => {
    dialog.current!.showModal();
    // Without an answer the company is not offered.
    if (!person.company) ask<{ company: unknown }>("login_options").then((o) => setCompany(!!o.company), () => {});
  }, []);
  const show = (which: typeof part) => {
    setSaid("");
    setPart(part === which ? null : which);
  };
  return (
    <dialog
      ref={dialog}
      className="acMenu"
      aria-label={t("acMenu")}
      onCancel={(e) => { e.preventDefault(); close(); }}
      // A press beside the menu is one on the dialog itself.
      onClick={(e) => e.target === e.currentTarget && close()}
    >
      <div className="who">
        <Avatar name={person.name} />
        <div><b>{person.name}</b><span className="acMu">{roleName(person.role, [], person.roleName)}</span></div>
      </div>
      <LanguageChoice />
      {!person.company && (
        <button type="button" className="item" aria-expanded={part === "password"} onClick={() => show("password")}>
          <Icon name="key" />{t("acChangePassword")}
        </button>
      )}
      {part === "password" && <Password done={() => { setPart(null); setSaid(t("acPasswordChanged")); }} />}
      {company && (
        <button type="button" className="item" aria-expanded={part === "company"} onClick={() => show("company")}>
          <Icon name="building" />{t("acLinkCompany")}
        </button>
      )}
      {part === "company" && <LinkCompany />}
      <button
        type="button"
        className="item"
        disabled={action.busy}
        onClick={() => action.run(async () => { await ask("signout_all"); }, () => { forget(); location.assign("/login"); })}
      >
        <Icon name="devices" />{t("acSignOutAll")}
      </button>
      <button
        type="button"
        className="item"
        disabled={action.busy}
        onClick={() => action.run(signOut, (answer) => { forget(); location.assign(answer.provider_url || "/login"); })}
      >
        <Icon name="out" />{t("acSignOut")}
      </button>
      <p className="acMu" role="status">{said}</p>
      <p className="acError" role="alert">{action.error}</p>
    </dialog>
  );
}

function OnRail() {
  const person = useMe();
  const [open, setOpen] = useState(false);
  if (!person) return null;
  return (
    <>
      <button type="button" className="railButton acMeButton" aria-haspopup="dialog" aria-expanded={open} aria-label={t("acMenu") + " · " + person.name} onClick={() => setOpen(true)}>
        <Avatar name={person.name} />
        <span>{person.name.split("@")[0]}</span>
      </button>
      {open && <Menu close={() => setOpen(false)} />}
    </>
  );
}

function install() {
  const rail = document.getElementById("rail");
  if (!rail || !me()) return;
  const slot = document.createElement("div");
  slot.className = "acMe";
  // Hidden rather than left out: the role may change while the page is open (ui/rail.ts).
  // The bear may lead there as well, which is no entry of the menu.
  if (!rail.querySelector('a[href="/admin"]:not(.home)')) {
    const link = document.createElement("a");
    link.href = "/admin";
    link.className = "acAdminLink";
    link.hidden = !mayOpen("/admin");
    if (location.pathname === "/admin") link.setAttribute("aria-current", "page");
    link.innerHTML =
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z M3 20c0-3.3 2.7-6 6-6s6 2.700 6 6 M16 5a3 3 0 0 1 0 6 M18 14.500c1.8.9 3 2.900 3 5.500"/></svg>';
    link.append(Object.assign(document.createElement("span"), { textContent: t("acAdminNav") }));
    slot.append(link);
  }
  const root = document.createElement("div");
  slot.append(root);
  rail.append(slot);
  createRoot(root).render(<OnRail />);
}
bars();
install();
