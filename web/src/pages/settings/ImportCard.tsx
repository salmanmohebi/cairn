import { FileUp } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useImporters, useRunImport, type ImportResult } from "@/api/imports";
import { Badge, Button, Card, ErrorBox, Input, Select, Textarea } from "@/components";

/** Import meeting minutes, reading lists or a cairn.yaml manifest (module H importers). */
export function ImportCard({ slug }: { slug: string }) {
  const importers = useImporters(slug);
  const run = useRunImport(slug);
  // git and hydra need a bundle made by the CLI on your machine; they are listed but explained.
  const kinds = importers.data ?? [];
  const [kind, setKind] = useState("minutes");
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [fetchMeta, setFetchMeta] = useState(false);
  const current = kinds.find((k) => k.kind === kind);

  const submit = (dryRun: boolean) => (e?: FormEvent) => {
    e?.preventDefault();
    const options: Record<string, unknown> = {};
    if (kind === "papers" && fetchMeta) options.fetch = true;
    run.mutate({ kind, text, file, options, dryRun });
  };
  const ready = !!file || !!text.trim();

  return (
    <Card title="Import">
      <form className="space-y-3" onSubmit={submit(false)}>
        <p className="text-sm text-muted">
          Bring in what you already have. Importing twice does not make duplicates. Use “Preview” first to see what would change.
        </p>
        <Select
          label="What to import"
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            run.reset();
          }}
          options={kinds.length ? kinds.map((k) => ({ value: k.kind, label: k.title })) : [{ value: "minutes", label: "Meeting minutes" }]}
          hint={current?.description}
        />
        {(kind === "git" || kind === "hydra") && (
          <p className="rounded-md bg-subtle px-3 py-2 text-xs text-muted">
            This needs a bundle made on your machine: run <code>cairn import {kind} …</code> with the CLI (see the docs), or upload the JSON bundle it writes.
          </p>
        )}
        <Textarea
          label="Paste text"
          rows={6}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={kind === "papers" ? "https://arxiv.org/abs/…\ndoi:10.…" : kind === "manifest" ? "locations:\n  - name: …" : "Date: 2026-11-03\nAttendees: …\n\nAction items\n- …"}
          className="font-mono text-xs"
          disabled={!!file}
        />
        <Input
          label="Or upload a text file"
          type="file"
          accept=".md,.txt,.yaml,.yml,.json,text/*"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        {kind === "papers" && (
          <label className="flex items-center gap-2 text-sm text-fg">
            <input type="checkbox" checked={fetchMeta} onChange={(e) => setFetchMeta(e.target.checked)} />
            Fetch titles and abstracts (arXiv, Crossref, OpenAlex)
          </label>
        )}
        <ErrorBox error={run.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="button" disabled={!ready} loading={run.isPending && run.variables?.dryRun} onClick={submit(true)}>
            Preview
          </Button>
          <Button type="submit" variant="primary" icon={<FileUp size={15} />} disabled={!ready} loading={run.isPending && !run.variables?.dryRun}>
            Import
          </Button>
        </div>
        {run.data && <ImportSummary result={run.data} />}
      </form>
    </Card>
  );
}

function ImportSummary({ result }: { result: ImportResult }) {
  return (
    <div className="space-y-2 rounded-md border border-line p-3 text-sm">
      <p className="font-medium text-fg">
        {result.dry_run ? "Preview (nothing was saved): " : "Done: "}
        {result.created} new, {result.updated} updated, {result.skipped} unchanged
      </p>
      {result.warnings.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-warn">
          {result.warnings.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
      )}
      {result.items.length > 0 && (
        <ul className="max-h-60 divide-y divide-line overflow-y-auto">
          {result.items.map((it) => (
            <li key={`${it.type}:${it.id}:${it.action}`} className="flex items-center gap-2 py-1.5">
              <Badge tone={it.action === "created" ? "ok" : it.action === "updated" ? "info" : "neutral"}>{it.action}</Badge>
              <span className="w-16 shrink-0 text-xs text-muted">{it.type}</span>
              {it.url && !result.dry_run ? (
                <Link to={it.url} className="min-w-0 truncate text-accent hover:underline">
                  {it.title}
                </Link>
              ) : (
                <span className="min-w-0 truncate">{it.title}</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
