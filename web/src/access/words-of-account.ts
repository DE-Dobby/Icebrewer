// The server puts the account menu after a page's own script, with a block of
// its sentences after the page's block, which alone would be read.
import { addStrings } from "../core/i18n.ts";

const blocks = document.querySelectorAll('script[id="i18n"]');
if (blocks.length > 1) addStrings(JSON.parse(blocks[blocks.length - 1]!.textContent!) as Record<string, string>);
