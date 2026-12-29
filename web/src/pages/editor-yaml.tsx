// The YAML beside the flow (see editor/YamlView.tsx).
import { YamlPanel } from "../yaml/Panel";
import type { YamlPart } from "../editor/YamlView";
import "../styles/yaml.css";

(window as { icebrewerYaml?: YamlPart }).icebrewerYaml = { YamlPanel };
