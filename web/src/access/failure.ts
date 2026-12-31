// Why a company sign-in did not end: the key which the server leaves in the
// address (/login?failed=) or keeps of a test sign-in. The address is anybody's
// to write, so only a key of these lists says more than the general sentence.
import type { Key } from "../core/i18n.ts";

/** What happened, and what to do now. */
type Said = [Key, Key];

const CANCELLED: Said = ["acFailCancelled", "acFailCancelledNext"];
const REFUSED: Said = ["acFailRefused", "acFailAskAdmin"];
const EXPIRED: Said = ["acFailExpired", "acFailExpiredNext"];
const CLOCKS: Said = ["acFailClock", "acFailClockNext"];
const SETUP: Said = ["acFailSetup", "acFailAskAdmin"];
const REACH: Said = ["acFailReach", "acFailReachNext"];
const OTHER: Said = ["acFailOther", "acFailExpiredNext"];

const KINDS: [Said, string[]][] = [
  [CANCELLED, ["oidcDenied"]],
  [REFUSED, ["oidcProviderError"]],
  [EXPIRED, ["signInExpired", "oidcState", "oidcChanged", "oidcCodeRefused", "oidcNonce"]],
  [CLOCKS, ["oidcClock", "oidcExpired"]],
  [REACH, ["oidcUnreachable", "oidcSlow", "oidcStatus"]],
  [SETUP, [
    "noCompanySignIn", "oidcAudience", "oidcBadEndpoint", "oidcBadIssuer", "oidcBadSetting", "oidcBadToken",
    "oidcCaFile", "oidcCallbackIssuer", "oidcCertificate", "oidcNoCode", "oidcNoDomain", "oidcNoSecret",
    "oidcNoSubject", "oidcNotJson", "oidcOtherIssuer", "oidcRedirect", "oidcSecretRefused", "oidcTenant",
    "oidcTokenInAddress", "oidcTokenIssuer", "oidcTooLarge", "oidcUnknownSetting",
  ]],
];

/** Refusals about this person, whose own sentence says what to do. */
const PERSON: Record<string, Key> = {
  accountDisabled: "accountDisabled",
  identityTaken: "identityTaken",
  waitingFull: "waitingFull",
  oidcOtherDomain: "oidcOtherDomain",
};

export function failure(key: string): { what: Key; next: Key | null } {
  if (Object.hasOwn(PERSON, key)) return { what: PERSON[key]!, next: null };
  const [what, next] = KINDS.find(([, keys]) => keys.includes(key))?.[0] ?? OTHER;
  return { what, next };
}

/** For an administrator who tries the settings: the sentence which names the
 * fault, where it needs no number or name which only the server has. */
const EXACT: Record<string, Key> = {
  oidcAudience: "oidcAudience",
  oidcBadIssuer: "oidcBadIssuer",
  oidcBadToken: "oidcBadToken",
  oidcCallbackIssuer: "oidcCallbackIssuer",
  oidcCertificate: "oidcCertificate",
  oidcCodeRefused: "oidcCodeRefused",
  oidcDenied: "oidcDenied",
  oidcNoCode: "oidcNoCode",
  oidcNoSecret: "oidcNoSecret",
  oidcNoSubject: "oidcNoSubject",
  oidcOtherDomain: "oidcOtherDomain",
  oidcOtherIssuer: "oidcOtherIssuer",
  oidcRedirect: "oidcRedirect",
  oidcSecretRefused: "oidcSecretRefused",
  oidcSlow: "oidcSlow",
  oidcTokenIssuer: "oidcTokenIssuer",
  oidcUnreachable: "oidcUnreachable",
};
export const exactFailure = (key: string): Key | null => (Object.hasOwn(EXACT, key) ? EXACT[key]! : null);
