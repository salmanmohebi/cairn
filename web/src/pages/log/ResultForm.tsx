import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ImagePlus, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api, errorMessage } from "@/api/client";
import type { Attachment, Stage } from "@/api/core";
import { RESULT_STATUSES, RESULT_STATUS_HELP, createResult, type Result, type ResultStatus } from "@/api/log";
import { Button, ErrorBox, Input, Modal, Select, Textarea } from "@/components";
import { Segmented } from "@/layout/LiteParts";
import { RefPicker, pickedFromInfo, toRefs, type PickedRef } from "./shared";
import { LOCKED, OUTCOMES, usePatchResult, type Outcome, type TrustResult } from "./resultTrust";
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import { SimilarItems } from "@/components/SimilarItems";

const RESULT_LABELS: Record<ResultStatus, string> = { draft: "Draft", checked: "Checked", published: "Published", retracted: "Retracted" };

const FIGURE_ACCEPT = "image/png,image/jpeg,image/gif,image/webp,image/svg+xml,application/pdf";

/** Upload figures for a result with the core attachments API. Returns the errors (if any). */
export async function uploadFigures(slug: string, resultId: string, files: { file: File; caption: string }[]): Promise<string[]> {
  const errors: string[] = [];
  for (const f of files) {
    const form = new FormData();
    form.append("file", f.file);
    form.append("target_type", "finding");
    form.append("target_id", resultId);
    form.append("caption", f.caption);
    try {
      await api.upload<Attachment>(`/projects/${slug}/attachments`, form);
    } catch (e) {
      errors.push(`${f.file.name}: ${errorMessage(e)}`);
    }
  }
  return errors;
}

/**
 * Share a new result, or edit one (pass `result`). A result is a Claim (one sentence) + its
 * Evidence (refs) + optional "Interpretation and limits", with an outcome (worked / did not work
 * / inconclusive) and figures. Without evidence it is saved as a draft. A published or retracted
 * result changes only with a one-line reason ("Amend…").
 */
export function ResultFormModal({ projectSlug, open, onClose, result, defaults }: { projectSlug: string; open: boolean; onClose: () => void; result?: TrustResult; defaults?: { evidence?: PickedRef[]; outcome?: Outcome } }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const create = useMutation({
    mutationFn: (body: Parameters<typeof createResult>[1] & { outcome?: Outcome }) => createResult(projectSlug, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", projectSlug] }),
  });
  const update = usePatchResult(projectSlug, result?.id ?? "");
  const m = result ? update : create;
  const amending = !!result && LOCKED.includes(result.status);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [outcome, setOutcome] = useState<Outcome>("positive");
  const [reason, setReason] = useState("");
  // a person shares a result to be seen: Published by default (agents with a log-only token make drafts)
  const [status, setStatus] = useState<ResultStatus>("published");
  // the stage is kept as it is (no field for it any more)
  const [stage, setStage] = useState<string>("");
  const [evidence, setEvidence] = useState<PickedRef[]>([]);
  const [files, setFiles] = useState<{ file: File; caption: string; preview: string }[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);

  useEffect(() => {
    if (!open) return;
    setTitle(result?.title ?? "");
    setBody(result?.body ?? "");
    setOutcome(result?.outcome ?? defaults?.outcome ?? "positive");
    setReason("");
    setStatus(result?.status ?? "published");
    setStage(result?.stage ?? "");
    setEvidence(result ? pickedFromInfo(result.evidence) : (defaults?.evidence ?? []));
    filesRef.current.forEach((f) => f.preview && URL.revokeObjectURL(f.preview));
    setFiles([]);
    setUploadErrors([]);
    m.reset();
  }, [open]); // reset when opened

  const filesRef = useRef(files);
  filesRef.current = files;
  useEffect(() => () => filesRef.current.forEach((f) => f.preview && URL.revokeObjectURL(f.preview)), []);
  const removeFile = (i: number) => {
    const f = files[i];
    if (f?.preview) URL.revokeObjectURL(f.preview);
    setFiles(files.filter((_, j) => j !== i));
  };

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    setFiles((cur) => [...cur, ...Array.from(list).map((file) => ({ file, caption: "", preview: file.type.startsWith("image/") ? URL.createObjectURL(file) : "" }))]);
  };

  const noEvidence = evidence.length === 0;
  // a claim without evidence stays a draft (the server says the same)
  const shownStatus: ResultStatus = noEvidence && status !== "retracted" && !result?.checked_at ? "draft" : status;
  const ready = !!title.trim() && (!amending || !!reason.trim());
  const submit = (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!ready) return;
    const fields = { title: title.trim(), body, status: shownStatus, outcome, evidence: toRefs(evidence) };
    const done = {
      onSuccess: async (r: Result) => {
          if (files.length) {
            setUploading(true);
            const errs = await uploadFigures(projectSlug, r.id, files);
            setUploading(false);
            qc.invalidateQueries({ queryKey: ["project", projectSlug] });
            if (errs.length) {
              setUploadErrors(errs);
              if (!result) navigate(`/p/${projectSlug}/results/${r.id}`);
              return;
            }
          }
          onClose();
          if (!result) navigate(`/p/${projectSlug}/results/${r.id}`);
        },
    };
    if (result) update.mutate({ ...fields, ...(amending ? { amend_reason: reason.trim() } : {}) }, done);
    else create.mutate({ ...fields, stage: (stage || null) as Stage | null }, done);
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={amending ? "Amend result" : result ? "Edit result" : "New result"}
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={m.isPending || uploading} disabled={!ready} onClick={() => submit()}>
            {amending ? "Amend" : result ? "Save" : shownStatus === "draft" ? "Save draft" : "Share result"}
          </Button>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <Input
          label="Claim"
          hint="One sentence: what did you find?"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Adding elevation lowers the RMSE by 12% in the Alps"
          required
          autoFocus
        />
        {!result && <SimilarItems projectSlug={projectSlug} title={title} kind="result" />}
        <RefPicker
          projectSlug={projectSlug}
          label="Evidence"
          hint={noEvidence ? "Which run or data? Without evidence the result stays a draft and cannot be checked." : "Runs, datasets, steps or papers that support the claim."}
          value={evidence}
          onChange={setEvidence}
        />
        <div>
          <div className="mb-1.5 text-sm font-medium text-fg" id="outcome-label">
            Outcome
          </div>
          <Segmented<Outcome> label="Outcome" value={outcome} onChange={setOutcome} options={OUTCOMES.map((o) => ({ value: o.value, label: o.label }))} />
          <p className="mt-1 text-meta text-muted">{OUTCOMES.find((o) => o.value === outcome)?.help}</p>
        </div>
        <Textarea
          label="Interpretation and limits (optional)"
          hint={
            <>
              What it means, how you got it, and where it may not hold. Markdown works. <FormattingHelp />
            </>
          }
          value={body}
          onChange={(e) => setBody(e.target.value)}
          rows={5}
        />
        {!result && (
          <div>
            <div className="mb-1.5 text-sm font-medium text-fg">Figures</div>
            <div className="flex flex-wrap gap-2">
              {files.map((f, i) => (
                <div key={i} className="w-36 rounded-md border border-line bg-subtle p-1.5">
                  <div className="relative flex h-20 items-center justify-center overflow-hidden rounded bg-surface">
                    {f.preview ? <img src={f.preview} alt="" className="h-full w-full object-contain" /> : <span className="px-1 text-xs break-all text-muted">{f.file.name}</span>}
                    <button type="button" onClick={() => removeFile(i)} className="absolute top-1 right-1 rounded bg-surface/90 p-0.5 text-muted hover:text-danger" aria-label="Remove figure">
                      <X size={12} />
                    </button>
                  </div>
                  <input
                    value={f.caption}
                    onChange={(e) => setFiles(files.map((x, j) => (j === i ? { ...x, caption: e.target.value } : x)))}
                    placeholder="Caption"
                    className="mt-1 h-7 w-full rounded border border-line bg-bg px-1.5 text-xs text-fg outline-none focus:border-accent"
                  />
                </div>
              ))}
              <label className="flex h-[7.5rem] w-36 cursor-pointer flex-col items-center justify-center gap-1 rounded-md border border-dashed border-line text-xs text-muted hover:border-accent hover:text-accent">
                <ImagePlus size={18} />
                Add figure
                <input type="file" accept={FIGURE_ACCEPT} multiple className="sr-only" onChange={(e) => addFiles(e.target.files)} />
              </label>
            </div>
            <p className="mt-1 text-xs text-muted">PNG, JPG, SVG, GIF, WebP or PDF. Small files only.</p>
          </div>
        )}
        <Select
          label="Status"
          wrapperClassName="sm:max-w-xs"
          hint={noEvidence ? "Add evidence to share it." : result?.status === "checked" ? undefined : "A teammate marks it checked on the result page."}
          value={shownStatus}
          disabled={noEvidence && shownStatus === "draft"}
          onChange={(e) => setStatus(e.target.value as ResultStatus)}
          // "checked" is set by a teammate with a note on the result page (decision D5)
          options={RESULT_STATUSES.filter((s) => s !== "checked" || result?.status === "checked").map((s) => ({ value: s, label: `${RESULT_LABELS[s]}: ${RESULT_STATUS_HELP[s].toLowerCase()}` }))}
        />
        {amending && (
          <Input
            label="Why this change?"
            hint="One line. It is kept in the log with the change."
            value={reason}
            maxLength={300}
            onChange={(e) => setReason(e.target.value)}
            placeholder="Fixed a typo in the number; the run is the same."
            required
          />
        )}
        {m.error && <ErrorBox error={errorMessage(m.error)} />}
        {uploadErrors.length > 0 && <ErrorBox title="The result was saved, but some figures were not uploaded" error={uploadErrors.join("\n")} />}
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}
