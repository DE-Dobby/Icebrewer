// One part of a page. A fault while it draws takes only this part away: the
// rest stays, with what the user typed and the draft, and the place says so.
import { Component, type ReactNode } from "react";
import { t } from "../core/i18n.ts";

interface Props {
  children: ReactNode;
  /** A part which failed is drawn again when this changes. */
  resetKey?: unknown;
  /** The sentence in the element which the place needs: a table row, a dialog. */
  wrap?: (sentence: ReactNode) => ReactNode;
}

export class Part extends Component<Props, { failed: boolean; key: unknown }> {
  state = { failed: false, key: this.props.resetKey };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  static getDerivedStateFromProps(props: Props, state: { key: unknown }) {
    return Object.is(props.resetKey, state.key) ? null : { failed: false, key: props.resetKey };
  }
  render() {
    if (!this.state.failed) return this.props.children;
    const sentence = <p className="error" role="alert">{t("drawFailed")}</p>;
    return this.props.wrap ? this.props.wrap(sentence) : sentence;
  }
}

/** For the jobs page, whose style knows its own error line only by its id. */
export const inRed = (sentence: ReactNode) => <div style={{ color: "#c04411" }}>{sentence}</div>;

/** For a dialog with its own root: the sentence and the way out. */
export const inDialog = (sentence: ReactNode) => (
  <>
    {sentence}
    <button type="button" className="bt" onClick={(e) => e.currentTarget.closest("dialog")?.close()}>{t("close")}</button>
  </>
);
