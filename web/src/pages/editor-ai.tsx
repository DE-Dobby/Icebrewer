// The AI screens, a part which the editor fetches when a job is shown.
import { Below, Over } from "../ai/App";
import "../ai/ai.css";

(window as { icebrewerAi?: object }).icebrewerAi = { Over, Below };
