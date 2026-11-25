import { ChevronDown, ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { errorMessage } from "@/api/client";
import { RUN_STATUSES, useCreateRun, useUpdateRun, type RunDetail, type RunStatus } from "@/api/log";
import { Button, ErrorBox, Input, Modal, Select, Textarea } from "@/components";
import { RefPicker, parseJsonObject, pickedFromInfo, toRefs, type PickedRef } from "./shared";

/** Register a new run, or edit one (pass `run`). */
export function RunFormModal({ projectSlug, open, onClose, run, groups = [] }: { projectSlug: string; open: boolean; onClose: () => void; run?: RunDetail; groups?: string[] }) {
  const navigate = useNavigate();
  const create = useCreateRun(projectSlug);
  const update = useUpdateRun(projectSlug, run?.id ?? "");
  const m = run ? update : create;
  const [name, setName] = useState("");
  const [group, setGroup] = useState("");
  const [status, setStatus] = useState<RunStatus>("planned");
  const [intent, setIntent] = useState("");
  const [modelSummary, setModelSummary] = useState("");
  const [tracker, setTracker] = useState("");
  const [config, setConfig] = useState("");
  const [metrics, setMetrics] = useState("");
  const [inputs, setInputs] = useState<PickedRef[]>([]);
  const [more, setMore] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName(run?.name ?? "");
    setGroup(run?.group ?? "");
    setStatus(run?.status ?? "planned");
    setIntent(run?.intent ?? "");
    setModelSummary(run?.model_summary ?? "");
    setTracker(run?.tracker_url ?? "");
    setConfig(run && Object.keys(run.config).length ? JSON.stringify(run.config, null, 2) : "");
    setMetrics(run && Object.keys(run.metrics).length ? JSON.stringify(run.metrics, null, 2) : "");
    setInputs(run ? pickedFromInfo(run.inputs) : []);
    setMore(!!run);
    m.reset();
    // only when the modal opens
  }, [open]);

  const [cfg, cfgErr] = parseJsonObject(config);
  const [met, metErr] = parseJsonObject(metrics);
  const valid = !!name.trim() && !cfgErr && !metErr;

  const submit = (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!valid) return;
    m.mutate(
      {
        name: name.trim(),
        group: group.trim(),
        status,
        intent,
        model_summary: modelSummary,
        tracker_url: tracker.trim(),
        config: cfg ?? {},
        metrics: met ?? {},
        inputs: toRefs(inputs),
        ...(run ? {} : { source: "web" }),
      },
      {
        onSuccess: (r) => {
          onClose();
          if (!run) navigate(`/p/${projectSlug}/runs/${r.id}`);
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={run ? "Edit run" : "Add a run"}
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!valid} onClick={() => submit()}>
            {run ? "Save" : "Register run"}
          </Button>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-[2fr_1fr]">
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="unet-elev-lr3e4" required autoFocus />
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as RunStatus)} options={[...RUN_STATUSES]} />
        </div>
        <Input label="Group" hint="Runs in the same group are compared together (a sweep, an ablation…)." value={group} onChange={(e) => setGroup(e.target.value)} list="run-groups" placeholder="elevation-ablation" />
        <datalist id="run-groups">
          {groups.filter(Boolean).map((g) => (
            <option key={g} value={g} />
          ))}
        </datalist>
        <Textarea label="Why does this run exist?" hint="The question it should answer. Markdown." value={intent} onChange={(e) => setIntent(e.target.value)} rows={3} placeholder="Check if elevation as an extra input lowers the RMSE in the Alps." />
        <RefPicker projectSlug={projectSlug} label="Made from" hint="Datasets, runs or steps this run used (lineage)." value={inputs} onChange={setInputs} />
        <button type="button" onClick={() => setMore(!more)} className="inline-flex items-center gap-1 text-sm text-accent hover:underline">
          {more ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Config, metrics and tracker
        </button>
        {more && (
          <div className="space-y-3">
            <Textarea label="Config (JSON)" value={config} onChange={(e) => setConfig(e.target.value)} rows={6} className="font-mono text-xs" placeholder='{"lr": 0.0003, "model": {"depth": 4}}' error={cfgErr ?? undefined} />
            <Textarea label="Metrics (JSON)" value={metrics} onChange={(e) => setMetrics(e.target.value)} rows={4} className="font-mono text-xs" placeholder='{"val_rmse": 0.41}' error={metErr ?? undefined} />
            <Input label="Model summary" value={modelSummary} onChange={(e) => setModelSummary(e.target.value)} placeholder="UNet, 4 levels, 7.8M parameters" />
            <Input label="Tracker link" hint="Weights & Biases, MLflow or similar." value={tracker} onChange={(e) => setTracker(e.target.value)} placeholder="https://wandb.ai/…" />
          </div>
        )}
        {m.error && <ErrorBox error={errorMessage(m.error)} />}
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}
