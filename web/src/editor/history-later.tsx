// The screens of the change history are a part of their own, fetched when the
// history is first opened. What the job's name says of it stays in the page.
import type { ComponentProps, ComponentType } from "react";
import { t } from "../core/i18n.ts";
import type { Screen as Opened } from "../history/Screen.tsx";
import { fetched } from "./fetched.tsx";

const useHistory = fetched<{ Screen: ComponentType<ComponentProps<typeof Opened>> }>("editor-history", "icebrewerHistory");

export function Screen(props: ComponentProps<typeof Opened>) {
  const { part, waiting } = useHistory();
  if (part) return <part.Screen {...props} />;
  return (
    <div style={{ padding: 24, display: "grid", gap: 16, justifyItems: "start" }}>
      {waiting}
      <button type="button" className="bt" onClick={() => props.onClose(false)}>{t("close")}</button>
    </div>
  );
}
