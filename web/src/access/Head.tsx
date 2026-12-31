// The title row of the admin screens: the four tabs, and the one action of a tab.
import type { ReactNode } from "react";
import { has } from "../core/can.ts";
import { t } from "../core/i18n.ts";

export type Tab = "people" | "roles" | "signin" | "record";

export const tabs = (): Tab[] => (has("admin") ? ["people", "roles", "signin", "record"] : ["record"]);

export function Head({ tab, open, children }: { tab: Tab; open: (tab: Tab) => void; children?: ReactNode }) {
  const names: Record<Tab, string> = {
    people: t("acTabPeople"), roles: t("acTabRoles"), signin: t("acTabSignIn"), record: t("acTabRecord"),
  };
  return (
    <div className="acHead">
      <h1>{t("acAdminNav")}</h1>
      <nav className="acSeg" aria-label={t("acAdminNav")}>
        {tabs().map((name) => (
          <a
            key={name}
            href={"/admin?tab=" + name}
            aria-current={name === tab ? "page" : undefined}
            onClick={(e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey) return;
              e.preventDefault();
              open(name);
            }}
          >
            {names[name]}
          </a>
        ))}
      </nav>
      <span className="acSpace" />
      {children}
    </div>
  );
}
