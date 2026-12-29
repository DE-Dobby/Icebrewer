// The drawer of files and tables (see canvas/FilesButton.tsx).
import type { DrawerPart } from "../canvas/FilesButton";
import { Drawer } from "../drawer/Drawer";
import "../styles/drawer.css";

(window as { icebrewerFiles?: DrawerPart }).icebrewerFiles = { Drawer };
