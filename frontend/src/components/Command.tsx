import { useState } from "react";
import Icon from "./Icon";

/** A command to paste somewhere else, with a copy button. */
export default function Command({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="cmd-block">
      <pre className="mono">{text}</pre>
      <button className="btn small" aria-label={`Copy the ${label} command`} onClick={copy}>
        <Icon name={copied ? "check" : "copy"} size={13} /> {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}
