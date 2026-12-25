// What one part offers to the places of another.
import type { LineageInfo } from "../canvas/lineage";
import { tellCanvas } from "../canvas/state";
import { marks } from "../dialogs/lineage/Section";
import { Search } from "../search";
import { DocCard } from "../steps/documents/DocCard";
import { ptStoppedRun } from "../steps/parts/stopped";
import { reveal } from "../steps/checks";
import { tableRepair } from "../steps/table";
import { runParts, searchTab } from "./registry";
import { resultParts } from "./Result";

resultParts.Documents = DocCard;
runParts.stopped = ptStoppedRun;
runParts.tableRepair = tableRepair;
runParts.checkReveal = reveal;
marks.show = (info) => tellCanvas({ lineage: info as (typeof info & LineageInfo) | null });
searchTab.Panel = Search;
