/** D5 "Check this doc": numbers in a doc that no run or result backs. */
import { Button, ErrorBox, Modal, Spinner } from "@/components";
import { useCheckNumbers } from "./proApi";

export function CheckNumbersModal({ open, onClose, slug, docId }: { open: boolean; onClose: () => void; slug: string; docId: string }) {
  const { data, isLoading, error } = useCheckNumbers(slug, docId, open);
  const nums = data?.numbers ?? [];
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Check this doc"
      footer={
        <Button variant="primary" onClick={onClose}>
          Done
        </Button>
      }
    >
      {isLoading ? (
        <Spinner label="Reading the doc" />
      ) : error ? (
        <ErrorBox error={error} />
      ) : nums.length === 0 ? (
        <p className="text-sm text-fg">Every number in this doc is linked to a run or a result.</p>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-fg">
            {nums.length === 1 ? "1 number is" : `${nums.length} numbers are`} not linked to a run or a result. A reader cannot check where {nums.length === 1 ? "it comes" : "they come"} from.
          </p>
          <ul className="divide-y divide-line rounded-control border border-line">
            {nums.map((n) => (
              <li key={`${n.line}-${n.value}`} className="flex gap-3 px-3 py-2 text-sm">
                <span className="w-16 shrink-0 font-semibold tabular-nums">{n.value}</span>
                <span className="min-w-0 text-muted">
                  <span className="mr-1.5 text-meta">line {n.line}</span>
                  {n.text}
                </span>
              </li>
            ))}
          </ul>
          <p className="text-meta text-muted">
            Write <code>[[run:name#metric]]</code> for a live value, <code>![[result:id]]</code> for a result card, or name the run or result on the same line.
          </p>
        </div>
      )}
    </Modal>
  );
}
