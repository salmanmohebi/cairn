/**
 * "Draft AI-use statement and contributions" (D6): a draft built from the agent sessions and the
 * project log. Which agents did what, for whom and in which stages; how many agent results a
 * person checked; CRediT roles per person. Edit it here, then copy it or download it as
 * Markdown or CITATION.cff. Opened from the "…" menu of a Submission:
 *
 *   const [open, setOpen] = useState(false);
 *   moreItems: [{ label: "Draft AI-use statement and contributions", onClick: () => setOpen(true) }]
 *   <AiUseStatementModal projectSlug={slug} submission={sub.slug} open={open} onClose={() => setOpen(false)} />
 */
import { Copy, Download } from "lucide-react";
import { useEffect, useState } from "react";
import { Button, ErrorBox, Modal, Spinner } from "@/components";
import { useUndoToast } from "@/components/UndoToast";
import { Segmented } from "@/layout/LiteParts";
import { useAiUseStatement } from "./sessions";

export function AiUseStatementModal({ projectSlug, submission, open, onClose }: { projectSlug: string; submission?: string; open: boolean; onClose: () => void }) {
  const q = useAiUseStatement(projectSlug, submission, open);
  const [tab, setTab] = useState<"md" | "cff">("md");
  const [md, setMd] = useState("");
  const [cff, setCff] = useState("");
  const toast = useUndoToast();
  useEffect(() => {
    if (q.data) {
      setMd(q.data.markdown);
      setCff(q.data.cff);
    }
  }, [q.data]);
  const text = tab === "md" ? md : cff;
  const name = tab === "md" ? "ai-use-and-contributions.md" : "CITATION.cff";
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast({ message: "Copied." });
    } catch {
      toast({ message: "Could not copy. Select the text and copy it by hand." });
    }
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: tab === "md" ? "text/markdown" : "text/yaml" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="AI use and contributions"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
          <Button icon={<Copy size={15} />} onClick={copy} disabled={!text}>
            Copy
          </Button>
          <Button variant="primary" icon={<Download size={15} />} onClick={download} disabled={!text}>
            Download {tab === "md" ? ".md" : ".cff"}
          </Button>
        </>
      }
    >
      <p className="mb-3 text-sm text-muted">
        A draft from the agent sessions and the project log. Check every line and edit it before you use it.
        {q.data && ` People checked ${q.data.agent_results_checked} of ${q.data.agent_results} agent results and reviewed ${q.data.sessions_reviewed} of ${q.data.sessions} agent sessions.`}
      </p>
      <div className="mb-2">
        <Segmented
          label="Format"
          value={tab}
          onChange={setTab}
          options={[
            { value: "md", label: "Markdown" },
            { value: "cff", label: "CITATION.cff" },
          ]}
        />
      </div>
      {q.isLoading && <Spinner label="Drafting…" />}
      <ErrorBox error={q.error} />
      {q.data && (
        <textarea
          aria-label={tab === "md" ? "AI-use statement (Markdown)" : "CITATION.cff"}
          value={text}
          onChange={(e) => (tab === "md" ? setMd(e.target.value) : setCff(e.target.value))}
          spellCheck={tab === "md"}
          className="h-80 w-full resize-y rounded-control border border-line bg-surface p-3 font-mono text-sm text-fg focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
        />
      )}
    </Modal>
  );
}
