// The dialogs for memory and a new connection (see editor/dialogs.tsx).
import { AddConnection } from "../dialogs/connection/AddConnection";
import { openMemory } from "../dialogs/memory/Memory";
import type { DialogsPart } from "../editor/dialogs";

(window as { icebrewerDialogs?: DialogsPart }).icebrewerDialogs = { AddConnection, openMemory };
