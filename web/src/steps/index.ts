// One line for each kind of panel; each calls registerStep (../editor/registry.ts).
import { registerDocSearch } from "../search";
import { registerChecks } from "./checks";
import { registerFile } from "./file";
import { registerTable } from "./table";
import "./filter";
import "./sql";
import "./python";
import "./collect";
import "./tidy";
import "./combine";
import "./summary";
import "./source";
import "./search";
import "../dialogs/results";
import "../dialogs";

registerChecks();
registerDocSearch();
registerFile();
registerTable();
