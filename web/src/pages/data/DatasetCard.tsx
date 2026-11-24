import { CircleAlert, Pencil, Plus, Trash } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import type { CardVariable, Dataset, DatasetCard } from "@/api/data";
import { useUpdateDataset } from "@/api/data";
import { Badge, Button, Card, EmptyState, ErrorBox, Input, Markdown, Table, Textarea } from "@/components";

const KNOWN = new Set(["summary", "variables", "temporal_coverage", "spatial_coverage", "resolution", "format", "size", "keywords", "citation", "creators", "known_limitations"]);

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 py-2 sm:grid-cols-[10rem_minmax(0,1fr)] sm:gap-4">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="min-w-0 text-sm text-fg">{children}</dd>
    </div>
  );
}

/** Full: the "Card" box with its edit button; Lite: the rows with a quiet heading, no box. */
function CardBox({ lite, editBtn, children }: { lite?: boolean; editBtn: ReactNode; children: ReactNode }) {
  if (!lite)
    return (
      <Card title="Card" actions={editBtn}>
        {children}
      </Card>
    );
  return (
    <section>
      <h2 className="mb-1 text-sm font-semibold text-muted">About the data</h2>
      {children}
    </section>
  );
}

function isEmptyCard(card: DatasetCard): boolean {
  return Object.entries(card).every(([, v]) => v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0) || (typeof v === "object" && !Array.isArray(v) && Object.keys(v as object).length === 0));
}

/** Read view of the dataset card (Croissant-like fields). */
export function DatasetCardView({ dataset, projectSlug, canWrite, onEdit, lite }: { dataset: Dataset; projectSlug: string; canWrite: boolean; onEdit: () => void; lite?: boolean }) {
  const card = dataset.card ?? {};
  const vars = card.variables ?? [];
  const tc = card.temporal_coverage ?? {};
  const sc = card.spatial_coverage ?? {};
  const res = card.resolution ?? {};
  const extra = Object.entries(card).filter(([k]) => !KNOWN.has(k));
  // Lite: no second edit button ("Edit the card" is in the "…" menu)
  const editBtn = canWrite && !lite && (
    <Button size="sm" icon={<Pencil size={14} />} onClick={onEdit}>
      Edit card
    </Button>
  );

  return (
    <div className="space-y-6">
      {dataset.description && (
        <Markdown projectSlug={projectSlug}>{dataset.description}</Markdown>
      )}
      {isEmptyCard(card) ? (
        lite ? (
          canWrite ? (
            <p className="text-sm text-muted">
              No card yet: what is in the data, coverage, resolution, known limits.{" "}
              <button type="button" onClick={onEdit} className="font-medium text-accent hover:underline">
                Write the card
              </button>
            </p>
          ) : null
        ) : (
        <EmptyState title="The card is empty" action={editBtn || undefined}>
          A dataset card says what is in the data: variables and units, time and space coverage, resolution and known limits. It helps the next person use the data right.
        </EmptyState>
        )
      ) : (
        <>
          {card.known_limitations && (lite ? (
            <section>
              <h2 className="mb-2 text-sm font-semibold text-muted">Known limitations</h2>
              <div className="border-l-2 border-warn pl-4 text-fg">
                <Markdown projectSlug={projectSlug} compact>
                  {card.known_limitations}
                </Markdown>
              </div>
            </section>
          ) : (
            <div className="rounded-lg border border-warn/40 bg-warn-soft p-4">
              <p className="mb-1 flex items-center gap-1.5 text-sm font-semibold text-warn">
                <CircleAlert size={15} aria-hidden /> Known limitations
              </p>
              <div className="text-fg">
                <Markdown projectSlug={projectSlug} compact>
                  {card.known_limitations}
                </Markdown>
              </div>
            </div>
          ))}
          <CardBox lite={lite} editBtn={editBtn}>
            <dl className={lite ? "" : "divide-y divide-line"}>
              {card.summary && (
                <Row label="Summary">
                  <Markdown projectSlug={projectSlug} compact>
                    {card.summary}
                  </Markdown>
                </Row>
              )}
              {(tc.start || tc.end || tc.description) && (
                <Row label="Time coverage">
                  {(tc.start || tc.end) && (
                    <span className="font-mono">
                      {tc.start || "…"} → {tc.end || "…"}
                    </span>
                  )}
                  {tc.description && <p className="text-muted">{tc.description}</p>}
                </Row>
              )}
              {(sc.bbox?.length || sc.crs || sc.description) && (
                <Row label="Space coverage">
                  {sc.bbox?.length === 4 && <span className="font-mono">W {sc.bbox[0]} · S {sc.bbox[1]} · E {sc.bbox[2]} · N {sc.bbox[3]}</span>}
                  {sc.crs && <span className="ml-2 text-muted">{sc.crs}</span>}
                  {sc.description && <p className="text-muted">{sc.description}</p>}
                </Row>
              )}
              {(res.spatial || res.temporal) && (
                <Row label="Resolution">
                  {[res.spatial && `${res.spatial} (space)`, res.temporal && `${res.temporal} (time)`].filter(Boolean).join(" · ")}
                </Row>
              )}
              {card.format && <Row label="Format">{card.format}</Row>}
              {card.size && <Row label="Size">{card.size}</Row>}
              {!!card.keywords?.length && (
                <Row label="Keywords">
                  <span className="flex flex-wrap gap-1">
                    {card.keywords.map((k) => (
                      <Badge key={k}>{k}</Badge>
                    ))}
                  </span>
                </Row>
              )}
              {!!card.creators?.length && <Row label="Creators">{card.creators.join(", ")}</Row>}
              {card.citation && (
                <Row label="Citation">
                  <span className="text-sm break-words">{card.citation}</span>
                </Row>
              )}
              {extra.map(([k, v]) => (
                <Row key={k} label={k}>
                  {typeof v === "string" || typeof v === "number" ? String(v) : <code className="font-mono text-xs break-all">{JSON.stringify(v)}</code>}
                </Row>
              ))}
            </dl>
          </CardBox>
          {vars.length > 0 && lite && (
            <section>
              <h2 className="mb-2 text-sm font-semibold text-muted">Variables ({vars.length})</h2>
              <dl className="space-y-1.5 text-sm">
                {vars.map((v) => (
                  <div key={v.name} className="flex flex-wrap gap-x-2">
                    <dt>
                      <code className="font-mono text-xs">{v.name}</code>
                    </dt>
                    <dd className="text-muted">{[v.description, v.units && `(${v.units})`].filter(Boolean).join(" ") || "—"}</dd>
                  </div>
                ))}
              </dl>
            </section>
          )}
          {vars.length > 0 && !lite && (
            <Card title={`Variables (${vars.length})`} flush>
              <Table
                columns={[
                  { key: "name", header: "Name", render: (v: CardVariable) => <code className="font-mono text-xs">{v.name}</code> },
                  { key: "description", header: "Description", render: (v: CardVariable) => v.description || <span className="text-muted">—</span> },
                  { key: "units", header: "Units", render: (v: CardVariable) => v.units || <span className="text-muted">—</span> },
                  { key: "dtype", header: "Type", hideOnMobile: true, render: (v: CardVariable) => v.dtype || <span className="text-muted">—</span> },
                ]}
                rows={vars}
                rowKey={(v) => v.name}
              />
            </Card>
          )}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- editor

type VarRow = { key: number; name: string; description: string; units: string; dtype: string };
let nextKey = 1;

const csv = (s: string) =>
  s
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

/** Form editor for the card. Unknown keys are kept as they are. */
export function DatasetCardEditor({ dataset, projectSlug, onDone }: { dataset: Dataset; projectSlug: string; onDone: () => void }) {
  const update = useUpdateDataset(projectSlug, dataset.id);
  const card = dataset.card ?? {};
  const [summary, setSummary] = useState(card.summary ?? "");
  const [vars, setVars] = useState<VarRow[]>([]);
  const [tStart, setTStart] = useState(card.temporal_coverage?.start ?? "");
  const [tEnd, setTEnd] = useState(card.temporal_coverage?.end ?? "");
  const [tDesc, setTDesc] = useState(card.temporal_coverage?.description ?? "");
  const [bbox, setBbox] = useState<string[]>((card.spatial_coverage?.bbox ?? ["", "", "", ""]).map(String));
  const [crs, setCrs] = useState(card.spatial_coverage?.crs ?? "");
  const [sDesc, setSDesc] = useState(card.spatial_coverage?.description ?? "");
  const [resS, setResS] = useState(card.resolution?.spatial ?? "");
  const [resT, setResT] = useState(card.resolution?.temporal ?? "");
  const [format, setFormat] = useState(card.format ?? "");
  const [size, setSize] = useState(card.size ?? "");
  const [keywords, setKeywords] = useState((card.keywords ?? []).join(", "));
  const [creators, setCreators] = useState((card.creators ?? []).join(", "));
  const [citation, setCitation] = useState(card.citation ?? "");
  const [limits, setLimits] = useState(card.known_limitations ?? "");
  const [err, setErr] = useState("");

  useEffect(() => {
    setVars((card.variables ?? []).map((v) => ({ key: nextKey++, name: v.name, description: v.description ?? "", units: v.units ?? "", dtype: v.dtype ?? "" })));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataset.id]);

  const setVar = (key: number, field: keyof Omit<VarRow, "key">, value: string) => setVars((vs) => vs.map((v) => (v.key === key ? { ...v, [field]: value } : v)));

  const save = () => {
    const box = bbox.map((x) => x.trim());
    let bboxNums: number[] | undefined;
    if (box.some(Boolean)) {
      const nums = box.map(Number);
      if (box.some((x) => !x) || nums.some((n) => !Number.isFinite(n))) return setErr("Give all four numbers of the box (west, south, east, north), or none.");
      bboxNums = nums;
    }
    const named = vars.filter((v) => v.name.trim());
    if (new Set(named.map((v) => v.name.trim())).size !== named.length) return setErr("Two variables have the same name.");
    setErr("");
    const extra = Object.fromEntries(Object.entries(card).filter(([k]) => !KNOWN.has(k)));
    const strip = <T extends Record<string, unknown>>(o: T) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== "" && v !== undefined)) as T;
    const next: DatasetCard = {
      ...extra,
      summary: summary.trim(),
      variables: named.map((v) => strip({ name: v.name.trim(), description: v.description.trim(), units: v.units.trim(), dtype: v.dtype.trim() })),
      temporal_coverage: strip({ start: tStart.trim(), end: tEnd.trim(), description: tDesc.trim() }),
      spatial_coverage: strip({ bbox: bboxNums, crs: crs.trim(), description: sDesc.trim() }),
      resolution: strip({ spatial: resS.trim(), temporal: resT.trim() }),
      format: format.trim(),
      size: size.trim(),
      keywords: csv(keywords),
      creators: csv(creators),
      citation: citation.trim(),
      known_limitations: limits.trim(),
    };
    update.mutate({ card: next }, { onSuccess: onDone });
  };

  return (
    <div className="space-y-6">
      <Card title="Edit card">
        <div className="space-y-4">
          <Textarea label="Summary" rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} placeholder="What is in this dataset, in two or three sentences." />
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Variables</legend>
            {vars.length === 0 && <p className="text-sm text-muted">No variables yet.</p>}
            {vars.map((v) => (
              <div key={v.key} className="grid grid-cols-2 gap-2 rounded-md border border-line p-2 sm:grid-cols-[1fr_2fr_1fr_1fr_auto] sm:border-0 sm:p-0">
                <Input aria-label="Name" placeholder="name" value={v.name} onChange={(e) => setVar(v.key, "name", e.target.value)} className="font-mono" />
                <Input aria-label="Description" placeholder="description" value={v.description} onChange={(e) => setVar(v.key, "description", e.target.value)} />
                <Input aria-label="Units" placeholder="units" value={v.units} onChange={(e) => setVar(v.key, "units", e.target.value)} />
                <Input aria-label="Type" placeholder="type (float32…)" value={v.dtype} onChange={(e) => setVar(v.key, "dtype", e.target.value)} />
                <Button variant="ghost" aria-label="Remove variable" icon={<Trash size={14} />} onClick={() => setVars((vs) => vs.filter((x) => x.key !== v.key))} />
              </div>
            ))}
            <Button size="sm" icon={<Plus size={14} />} onClick={() => setVars((vs) => [...vs, { key: nextKey++, name: "", description: "", units: "", dtype: "" }])}>
              Add variable
            </Button>
          </fieldset>
          <fieldset className="grid gap-3 sm:grid-cols-3">
            <legend className="mb-2 text-sm font-medium">Time coverage</legend>
            <Input label="Start" value={tStart} onChange={(e) => setTStart(e.target.value)} placeholder="2001-01-01" />
            <Input label="End" value={tEnd} onChange={(e) => setTEnd(e.target.value)} placeholder="2020-12-31" />
            <Input label="Note" value={tDesc} onChange={(e) => setTDesc(e.target.value)} placeholder="e.g. winters only" />
          </fieldset>
          <fieldset className="space-y-3">
            <legend className="mb-2 text-sm font-medium">Space coverage</legend>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {["West", "South", "East", "North"].map((label, i) => (
                <Input key={label} label={label} inputMode="decimal" value={bbox[i] ?? ""} onChange={(e) => setBbox((b) => b.map((x, j) => (j === i ? e.target.value : x)))} />
              ))}
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <Input label="CRS" value={crs} onChange={(e) => setCrs(e.target.value)} placeholder="EPSG:4326" />
              <Input label="Note" value={sDesc} onChange={(e) => setSDesc(e.target.value)} placeholder="e.g. the Alps above 1000 m" />
            </div>
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Resolution in space" value={resS} onChange={(e) => setResS(e.target.value)} placeholder="1 km" />
            <Input label="Resolution in time" value={resT} onChange={(e) => setResT(e.target.value)} placeholder="daily" />
            <Input label="Format" value={format} onChange={(e) => setFormat(e.target.value)} placeholder="Zarr, NetCDF, Parquet…" />
            <Input label="Size" value={size} onChange={(e) => setSize(e.target.value)} placeholder="about 2 TB" />
            <Input label="Keywords" value={keywords} onChange={(e) => setKeywords(e.target.value)} hint="Separate with commas." />
            <Input label="Creators" value={creators} onChange={(e) => setCreators(e.target.value)} hint="People or groups, separated by commas." />
          </div>
          <Textarea label="Citation" rows={2} value={citation} onChange={(e) => setCitation(e.target.value)} />
          <Textarea label="Known limitations" rows={4} value={limits} onChange={(e) => setLimits(e.target.value)} hint="Gaps, biases, things to watch out for. Markdown works." />
          {err && <ErrorBox error={err} />}
          {update.error && <ErrorBox error={update.error} />}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onDone}>
              Cancel
            </Button>
            <Button variant="primary" onClick={save} loading={update.isPending}>
              Save card
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
