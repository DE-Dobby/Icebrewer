// The screens of the change history, a part of the editor page. It runs after
// the page, which shares what it has (shared-code.ts, shared-history.ts).
import { Screen } from "../history/Screen.tsx";

(window as { icebrewerHistory?: object }).icebrewerHistory = { Screen };
