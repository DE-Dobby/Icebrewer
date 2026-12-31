// The button of the failure notices at the head of the list. Its dialog comes
// when it is first pressed (NoticesDialog.tsx).
import { useEffect, useState } from "react";
import { readData, send } from "../api/client.ts";
import { t } from "../core/i18n.ts";
import { more } from "./more.ts";

export function Notices() {
  const [set, setSet] = useState<boolean | null>(null);
  // Where it cannot be read the button is not there.
  useEffect(() => void send("notify_get", {}).then(readData<{ set: boolean; error?: string }>)
    .then((found) => found.error || setSet(found.set), () => {}), []);
  return set === null ? null : (
    <button type="button" id="notices" className="bt" data-set={set || undefined}
      onClick={() => void more().then((part) => part.openNotices(setSet), () => {})}>
      {set && <i aria-hidden="true" />}
      {t(set ? "notifyShortOn" : "notifyShort")}
    </button>
  );
}
