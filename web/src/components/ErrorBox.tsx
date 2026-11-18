import clsx from "clsx";
import { CircleExclamationPoint } from "lucide-react";
import { ApiError, errorMessage } from "@/api/client";

/** Shows an error (ApiError, Error or text). Renders nothing when error is empty. */
export function ErrorBox({ error, title, className }: { error: unknown; title?: string; className?: string }) {
  if (!error) return null;
  const notFound = error instanceof ApiError && error.status === 404;
  return (
    <div role="alert" className={clsx("flex gap-2.5 rounded-md border border-danger/30 bg-danger-soft px-3 py-2.5 text-sm text-danger", className)}>
      <CircleExclamationPoint size={16} className="mt-0.5 shrink-0" aria-hidden />
      <div>
        {(title || notFound) && <p className="font-medium">{title ?? "Not found"}</p>}
        <p>{typeof error === "string" ? error : errorMessage(error)}</p>
      </div>
    </div>
  );
}
