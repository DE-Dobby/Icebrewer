// The panels of SQL and Python steps (see editor/later.tsx).
import { PythonStep } from "../steps/python/Panel";
import { SqlStep } from "../steps/sql/Panel";
import { Question } from "../steps/collect/NewTables";
import type { CodePart } from "../editor/later";
import "../styles/sql-step.css";
import "../styles/code.css";
import "../styles/collect.css";

(window as { icebrewerCode?: CodePart }).icebrewerCode = { SqlStep, PythonStep, Question };
