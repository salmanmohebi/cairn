import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { DATASET_ROLES, DATASET_STATUSES, useCreateDataset, useUpdateDataset, type Dataset, type DatasetRole, type DatasetStatus } from "@/api/data";
import { Button, ErrorBox, Input, Modal, Select, Textarea } from "@/components";

export const ROLE_HINT: Record<DatasetRole, string> = {
  input: "Input: data the work starts from",
  target: "Target: what the model should predict",
  auxiliary: "Auxiliary: extra data that helps (masks, elevation…)",
  derived: "Derived: made from other datasets",
  output: "Output: predictions or results",
  other: "Other",
};

/** Create a dataset, or edit its name, role, status, license, version and description. */
export function DatasetFormModal({ open, onClose, projectSlug, dataset }: { open: boolean; onClose: () => void; projectSlug: string; dataset?: Dataset }) {
  const navigate = useNavigate();
  const create = useCreateDataset(projectSlug);
  const update = useUpdateDataset(projectSlug, dataset?.id ?? "");
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [role, setRole] = useState<DatasetRole>("input");
  const [status, setStatus] = useState<DatasetStatus>("active");
  const [sourceUrl, setSourceUrl] = useState("");
  const [license, setLicense] = useState("");
  const [version, setVersion] = useState("");
  const [description, setDescription] = useState("");

  useEffect(() => {
    if (!open) return;
    setName(dataset?.name ?? "");
    setSlug(dataset?.slug ?? "");
    setRole(dataset?.role ?? "input");
    setStatus(dataset?.status ?? "active");
    setSourceUrl(dataset?.source_url ?? "");
    setLicense(dataset?.license ?? "");
    setVersion(dataset?.version ?? "");
    setDescription(dataset?.description ?? "");
    create.reset();
    update.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, dataset?.id]);

  const busy = create.isPending || update.isPending;
  const error = create.error ?? update.error;
  const submit = () => {
    if (!name.trim()) return;
    const body = { name: name.trim(), role, status, source_url: sourceUrl.trim(), license: license.trim(), version: version.trim(), description };
    if (dataset) {
      update.mutate({ ...body, ...(slug.trim() && slug.trim() !== dataset.slug ? { slug: slug.trim() } : {}) }, { onSuccess: onClose });
    } else {
      create.mutate(
        { ...body, slug: slug.trim() || null },
        {
          onSuccess: (ds) => {
            onClose();
            navigate(`/p/${projectSlug}/datasets/${ds.id}`);
          },
        },
      );
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={dataset ? "Edit dataset" : "Add a dataset"}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={busy} disabled={!name.trim()}>
            {dataset ? "Save" : "Add dataset"}
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-[2fr_1fr]">
          <Input label="Name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Snow cover maps (daily)" />
          <Input label="Short name" value={slug} onChange={(e) => setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9._-]/g, "-"))} placeholder="made from the name" hint="Used in links like [[dataset:short-name]]." className="font-mono" />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Role" value={role} onChange={(e) => setRole(e.target.value as DatasetRole)} options={DATASET_ROLES.map((r) => ({ value: r, label: r }))} hint={ROLE_HINT[role]} />
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as DatasetStatus)} options={[...DATASET_STATUSES]} hint={status === "deprecated" ? "People will be told not to use it." : undefined} />
        </div>
        <Input label="Source" value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} placeholder="https://… where the data comes from" />
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="License" value={license} onChange={(e) => setLicense(e.target.value)} placeholder="e.g. CC-BY-4.0" />
          <Input label="Version" value={version} onChange={(e) => setVersion(e.target.value)} placeholder="e.g. v2.1 or 2024-03" />
        </div>
        <Textarea label="Description" rows={5} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What it is and how it is used here. Markdown works." />
        {error && <ErrorBox error={error} />}
        <button type="submit" className="hidden" />
      </form>
    </Modal>
  );
}
