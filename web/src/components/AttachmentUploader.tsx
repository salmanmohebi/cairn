/**
 * Attachments of an entity: list (thumbnails, captions) and upload (module J owns this file).
 * Props: { projectSlug, targetType, targetId }. API: /api/projects/{slug}/attachments (multipart).
 * Editors can drag & drop files (or pick them), see a preview, add a caption, upload,
 * change captions and delete. Everyone who can read the project sees the figures.
 *
 * Also exported for composers that upload after creating the entity:
 *   <FileStager files={staged} onChange={setStaged} />  and  uploadStaged(slug, type, id, staged)
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Download, FileText, ImageUp, Pencil, Trash, X } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type DragEvent } from "react";
import { api, errorMessage } from "@/api/client";
import { qk, useAttachments, useCanWrite, type Attachment } from "@/api/core";
import { Button } from "./Button";
import { Input } from "./Input";
import { Modal } from "./Modal";
import { Spinner } from "./Spinner";

export type AttachmentUploaderProps = { projectSlug: string; targetType: string; targetId: string; className?: string; title?: string };

export const ACCEPT = "image/png,image/jpeg,image/gif,image/webp,image/svg+xml,application/pdf,.png,.jpg,.jpeg,.gif,.webp,.svg,.pdf";
const OK_EXT = /\.(png|jpe?g|gif|webp|svg|pdf)$/i;

export type StagedFile = { key: string; file: File; caption: string; preview: string | null };

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function isImage(type: string, name: string) {
  return type.startsWith("image/") || /\.(png|jpe?g|gif|webp|svg)$/i.test(name);
}

/** Turn picked/dropped files into staged files (with object URL previews). Rejects unsupported types. */
export function stageFiles(list: FileList | File[]): { staged: StagedFile[]; rejected: string[] } {
  const staged: StagedFile[] = [];
  const rejected: string[] = [];
  for (const file of Array.from(list)) {
    if (!OK_EXT.test(file.name)) {
      rejected.push(file.name);
      continue;
    }
    staged.push({
      key: `${file.name}-${file.size}-${Math.random().toString(36).slice(2)}`,
      file,
      caption: "",
      preview: isImage(file.type, file.name) ? URL.createObjectURL(file) : null,
    });
  }
  return { staged, rejected };
}

export async function uploadStaged(slug: string, targetType: string, targetId: string, staged: StagedFile[]): Promise<Attachment[]> {
  const out: Attachment[] = [];
  for (const s of staged) {
    const form = new FormData();
    form.append("file", s.file, s.file.name);
    form.append("target_type", targetType);
    form.append("target_id", targetId);
    form.append("caption", s.caption);
    out.push(await api.upload<Attachment>(`/projects/${slug}/attachments`, form));
  }
  return out;
}

/** Drop zone + list of staged files with preview and caption. Controlled. */
export function FileStager({ files, onChange, disabled, compact }: { files: StagedFile[]; onChange: (f: StagedFile[]) => void; disabled?: boolean; compact?: boolean }) {
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [rejected, setRejected] = useState<string[]>([]);
  const latest = useRef(files);
  latest.current = files;
  useEffect(() => () => latest.current.forEach((f) => f.preview && URL.revokeObjectURL(f.preview)), []);

  const add = (list: FileList | File[]) => {
    const { staged, rejected: bad } = stageFiles(list);
    setRejected(bad);
    if (staged.length) onChange([...files, ...staged]);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    if (!disabled && e.dataTransfer.files.length) add(e.dataTransfer.files);
  };
  return (
    <div className="space-y-2">
      <label
        htmlFor={inputId}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
        className={clsx(
          "flex cursor-pointer items-center justify-center gap-2 rounded-md border border-dashed text-sm transition-colors",
          compact ? "px-3 py-2" : "px-3 py-4",
          over ? "border-accent bg-accent-soft text-fg" : "border-line text-muted hover:border-line-strong hover:text-fg",
          disabled && "pointer-events-none opacity-50",
        )}
      >
        <ImageUp size={16} aria-hidden />
        <span>
          Drop figures here or <span className="font-medium text-accent">choose files</span>
          {!compact && <span className="block text-xs text-muted">PNG, JPG, SVG, GIF, WebP or PDF</span>}
        </span>
        <input
          ref={input}
          id={inputId}
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          disabled={disabled}
          onChange={(e) => {
            if (e.target.files) add(e.target.files);
            e.target.value = "";
          }}
        />
      </label>
      {rejected.length > 0 && <p className="text-xs text-danger">Not supported: {rejected.join(", ")}. Use images or PDF.</p>}
      {files.length > 0 && (
        <ul className="space-y-2">
          {files.map((f) => (
            <li key={f.key} className="flex items-center gap-2 rounded-md border border-line bg-bg p-1.5">
              {f.preview ? (
                <img src={f.preview} alt="" className="h-12 w-12 shrink-0 rounded object-cover" />
              ) : (
                <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded bg-subtle text-muted">
                  <FileText size={18} aria-hidden />
                </span>
              )}
              <div className="min-w-0 flex-1">
                <p className="truncate text-xs text-muted">
                  {f.file.name} · {formatBytes(f.file.size)}
                </p>
                <input
                  value={f.caption}
                  disabled={disabled}
                  onChange={(e) => onChange(files.map((x) => (x.key === f.key ? { ...x, caption: e.target.value } : x)))}
                  placeholder="Caption (optional)"
                  aria-label={`Caption for ${f.file.name}`}
                  className="mt-0.5 w-full rounded border border-transparent bg-transparent px-1 py-0.5 text-sm text-fg placeholder:text-muted/70 focus:border-line focus:outline-none"
                />
              </div>
              <button
                type="button"
                disabled={disabled}
                onClick={() => {
                  if (f.preview) URL.revokeObjectURL(f.preview);
                  onChange(files.filter((x) => x.key !== f.key));
                }}
                className="rounded p-1 text-muted hover:bg-subtle hover:text-fg"
                aria-label={`Remove ${f.file.name}`}
              >
                <X size={14} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Thumbnail of a saved attachment (image or file icon). */
export function AttachmentThumb({ att, className, onClick }: { att: Pick<Attachment, "url" | "filename" | "content_type" | "caption">; className?: string; onClick?: () => void }) {
  const img = isImage(att.content_type, att.filename);
  const inner = img ? (
    <img src={att.url} alt={att.caption || att.filename} loading="lazy" className="h-full w-full object-cover" />
  ) : (
    <span className="flex h-full w-full flex-col items-center justify-center gap-1 p-2 text-muted">
      <FileText size={20} aria-hidden />
      <span className="max-w-full truncate text-[11px]">{att.filename}</span>
    </span>
  );
  const cls = clsx("block overflow-hidden rounded-md border border-line bg-subtle", className);
  if (onClick)
    return (
      <button type="button" onClick={onClick} className={cls} title={att.caption || att.filename}>
        {inner}
      </button>
    );
  return (
    <a href={att.url} target="_blank" rel="noopener noreferrer" className={cls} title={att.caption || att.filename}>
      {inner}
    </a>
  );
}

export function AttachmentUploader({ projectSlug, targetType, targetId, className, title = "Figures and files" }: AttachmentUploaderProps) {
  const qc = useQueryClient();
  const canWrite = useCanWrite(projectSlug);
  const { data, isLoading, error } = useAttachments(projectSlug, targetType, targetId);
  const [staged, setStaged] = useState<StagedFile[]>([]);
  const [viewing, setViewing] = useState<Attachment | null>(null);
  const [editing, setEditing] = useState<{ id: string; caption: string } | null>(null);
  const key = qk.attachments(projectSlug, targetType, targetId);
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: key });
    qc.invalidateQueries({ queryKey: ["project", projectSlug, "feed"] });
  };

  const upload = useMutation({
    mutationFn: () => uploadStaged(projectSlug, targetType, targetId, staged),
    onSuccess: () => {
      staged.forEach((f) => f.preview && URL.revokeObjectURL(f.preview));
      setStaged([]);
      invalidate();
    },
    onError: invalidate, // some files may have been saved
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/projects/${projectSlug}/attachments/${id}`),
    onSuccess: () => {
      setViewing(null);
      invalidate();
    },
  });
  const saveCaption = useMutation({
    mutationFn: ({ id, caption }: { id: string; caption: string }) => api.patch<Attachment>(`/projects/${projectSlug}/attachments/${id}`, { caption }),
    onSuccess: (a) => {
      setEditing(null);
      setViewing((v) => (v && v.id === a.id ? a : v));
      invalidate();
    },
  });

  const items = useMemo(() => data?.items ?? [], [data]);
  if (!isLoading && !canWrite && items.length === 0) return null;

  return (
    <section className={clsx("space-y-2", className)} aria-label={title}>
      <h3 className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-muted">
        <span>{title}</span>
        {items.length > 0 && <span className="font-normal normal-case">{items.length}</span>}
      </h3>
      {isLoading && <Spinner size={14} />}
      {error && <p className="text-xs text-danger">{errorMessage(error)}</p>}
      {items.length > 0 && (
        <div className="grid grid-cols-3 gap-2">
          {items.map((a) => (
            <figure key={a.id} className="min-w-0">
              <AttachmentThumb att={a} className="aspect-square w-full" onClick={() => setViewing(a)} />
              {a.caption && <figcaption className="mt-0.5 truncate text-[11px] text-muted">{a.caption}</figcaption>}
            </figure>
          ))}
        </div>
      )}
      {canWrite && (
        <>
          <FileStager files={staged} onChange={setStaged} disabled={upload.isPending} compact />
          {staged.length > 0 && (
            <div className="flex items-center justify-end gap-2">
              <Button size="sm" variant="ghost" onClick={() => setStaged([])} disabled={upload.isPending}>
                Clear
              </Button>
              <Button size="sm" variant="primary" loading={upload.isPending} onClick={() => upload.mutate()}>
                Upload {staged.length > 1 ? `${staged.length} files` : "file"}
              </Button>
            </div>
          )}
          {upload.isError && <p className="text-xs text-danger">{errorMessage(upload.error)}</p>}
        </>
      )}

      <Modal
        open={!!viewing}
        onClose={() => {
          setViewing(null);
          setEditing(null);
        }}
        title={viewing?.filename}
        size="xl"
        footer={
          viewing && (
            <>
              {canWrite && (
                <Button
                  variant="danger"
                  size="sm"
                  icon={<Trash size={14} />}
                  loading={remove.isPending}
                  onClick={() => window.confirm(`Delete "${viewing.filename}"?`) && remove.mutate(viewing.id)}
                >
                  Delete
                </Button>
              )}
              <a href={`${viewing.url}?download=1`} className="inline-flex h-7 items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 text-xs font-medium hover:bg-subtle">
                <Download size={14} /> Download
              </a>
            </>
          )
        }
      >
        {viewing && (
          <div className="space-y-3">
            {isImage(viewing.content_type, viewing.filename) ? (
              <img src={viewing.url} alt={viewing.caption || viewing.filename} className="mx-auto max-h-[60vh] rounded-md border border-line bg-white object-contain" />
            ) : (
              <a href={viewing.url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-2 text-sm text-accent hover:underline">
                <FileText size={18} /> Open {viewing.filename}
              </a>
            )}
            {editing?.id === viewing.id ? (
              <form
                className="flex items-end gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  saveCaption.mutate(editing);
                }}
              >
                <Input label="Caption" value={editing.caption} onChange={(e) => setEditing({ ...editing, caption: e.target.value })} wrapperClassName="flex-1" autoFocus />
                <Button type="submit" size="md" variant="primary" loading={saveCaption.isPending}>
                  Save
                </Button>
              </form>
            ) : (
              <div className="flex items-start justify-between gap-2">
                <p className={clsx("text-sm", viewing.caption ? "text-fg" : "text-muted")}>{viewing.caption || "No caption."}</p>
                {canWrite && (
                  <Button size="sm" variant="ghost" icon={<Pencil size={13} />} onClick={() => setEditing({ id: viewing.id, caption: viewing.caption })}>
                    Edit caption
                  </Button>
                )}
              </div>
            )}
            <p className="text-xs text-muted">{formatBytes(viewing.size_bytes)}</p>
            {(remove.isError || saveCaption.isError) && <p className="text-xs text-danger">{errorMessage(remove.error ?? saveCaption.error)}</p>}
          </div>
        )}
      </Modal>
    </section>
  );
}
