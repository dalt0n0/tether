import Icon from "./Icon";

/** A file as the server stores it on a message. */
export interface FileRef {
  id: string;
  name: string;
  kind: "image" | "pdf" | "document" | "text";
  mime: string;
  size: number;
  pages?: number;
}

/** A file picked in the composer: uploading, ready (has ref) or refused (has error). */
export interface Pending {
  key: string;
  name: string;
  size: number;
  ref?: FileRef;
  error?: string;
}

export const ACCEPT = "image/png,image/jpeg,image/gif,image/webp,application/pdf,.docx,.xlsx,.pptx,.txt,.log,.csv,.json,.xml,.yaml,.yml,.md,.ps1,.psm1,.psd1,.bat,.cmd,.sh,.py,.reg,.ini,.conf,.cfg,.html,.htm,text/*";

export function fmtSize(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

const url = (id: string, download = false) => `/api/attachments/${encodeURIComponent(id)}${download ? "?download=true" : ""}`;

export async function uploadFile(file: File): Promise<FileRef> {
  const res = await fetch(`/api/attachments?name=${encodeURIComponent(file.name || "pasted-image.png")}`, {
    method: "POST",
    body: file,
    headers: { "Content-Type": "application/octet-stream" },
    credentials: "same-origin",
  });
  if (!res.ok) {
    let msg = res.status === 413 ? "This file is too large." : res.statusText || "Upload failed.";
    try {
      const j = await res.json();
      if (typeof j.detail === "string") msg = j.detail;
    } catch {}
    throw new Error(msg);
  }
  return res.json();
}

export function forgetUpload(id: string) {
  fetch(url(id), { method: "DELETE", credentials: "same-origin" }).catch(() => {});
}

const label = (f: FileRef) => (f.kind === "pdf" ? `PDF${f.pages ? ` · ${f.pages} page${f.pages === 1 ? "" : "s"}` : ""}` : f.kind === "document" ? "Document" : f.kind === "text" ? "Text" : "Image");

/** Files picked in the composer, before sending. */
export function PendingFiles({ files, onRemove }: { files: Pending[]; onRemove: (key: string) => void }) {
  if (!files.length) return null;
  return (
    <div className="file-tray">
      {files.map((f) => (
        <div key={f.key} className={"file-chip" + (f.error ? " bad" : "") + (!f.ref && !f.error ? " busy" : "")} title={f.error || f.name}>
          {f.ref?.kind === "image" ? <img src={url(f.ref.id)} alt="" /> : <span className="file-ico"><Icon name={f.error ? "warn" : "file"} size={16} /></span>}
          <span className="file-meta">
            <span className="file-name">{f.name}</span>
            <span className="file-sub">{f.error ? f.error : f.ref ? `${label(f.ref)} · ${fmtSize(f.size)}` : "Uploading…"}</span>
          </span>
          <button className="file-x" aria-label={`Remove ${f.name}`} onClick={() => onRemove(f.key)}><Icon name="x" size={13} /></button>
        </div>
      ))}
    </div>
  );
}

/** Files on a sent message: images as thumbnails that open full size, the rest as downloads. */
export function SentFiles({ files }: { files: FileRef[] }) {
  if (!files.length) return null;
  return (
    <div className="file-row">
      {files.map((f) =>
        f.kind === "image" ? (
          <a key={f.id} className="file-thumb" href={url(f.id)} target="_blank" rel="noopener noreferrer" title={f.name}>
            <img src={url(f.id)} alt={f.name} loading="lazy" />
          </a>
        ) : (
          <a key={f.id} className="file-chip" href={url(f.id, true)} title={`Download ${f.name}`}>
            <span className="file-ico"><Icon name="file" size={16} /></span>
            <span className="file-meta">
              <span className="file-name">{f.name}</span>
              <span className="file-sub">{label(f)} · {fmtSize(f.size)}</span>
            </span>
          </a>
        ),
      )}
    </div>
  );
}
