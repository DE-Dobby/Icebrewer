// The schedule screens, a part which the editor and the list of jobs fetch
// when first needed (schedule/part.ts).
import { createRoot, type Root } from "react-dom/client";
import { Panel, type PanelProps } from "../schedule/Panel";
import { Cell, Tab } from "../schedule/Tab";
import "../schedule/schedule.css";

const roots = new WeakMap<Element, Root>();
function rootOf(host: Element) {
  let root = roots.get(host);
  if (!root) roots.set(host, (root = createRoot(host)));
  return root;
}

(window as { icebrewerSchedule?: object }).icebrewerSchedule = {
  Tab,
  Cell,
  panel(host: Element, props: PanelProps) {
    rootOf(host).render(<Panel key={String(props.job)} {...props} />);
  },
  drop(host: Element) {
    roots.get(host)?.unmount();
    roots.delete(host);
  },
};
