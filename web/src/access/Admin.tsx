import { useState } from "react";
import { Part } from "../ui/Part.tsx";
import { useMe } from "../core/can.ts";
import { tabs } from "./Head.tsx";
import type { Tab } from "./Head.tsx";
import { People } from "./People.tsx";
import { Record } from "./Record.tsx";
import { Roles } from "./Roles.tsx";
import { SignInSettings } from "./SignInSettings.tsx";

const SCREENS = { people: People, roles: Roles, signin: SignInSettings, record: Record };

export function Admin() {
  useMe();
  const [asked, setTab] = useState(() => new URLSearchParams(location.search).get("tab") as Tab);
  const allowed = tabs();
  const tab = allowed.includes(asked) ? asked : allowed[0]!;
  const Screen = SCREENS[tab];
  const open = (name: Tab) => {
    history.replaceState(null, "", "/admin?tab=" + name);
    setTab(name);
  };
  return <Part key={tab}><Screen open={open} /></Part>;
}
