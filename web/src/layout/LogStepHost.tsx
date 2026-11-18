/** Shows the "Log a step" form when some page calls openLogStep() (see layout/logStep.ts). */
import { Suspense, lazy, useEffect, useState } from "react";
import { useCanWrite } from "@/api/core";
import { LOG_STEP_EVENT, type LogStepDefaults } from "./logStep";

const LogStepModal = lazy(() => import("@/pages/log/shared").then((m) => ({ default: m.LogStepModal })));

export function LogStepHost({ slug }: { slug: string }) {
  const canWrite = useCanWrite(slug);
  const [defaults, setDefaults] = useState<LogStepDefaults | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onOpen = (e: Event) => {
      setDefaults((e as CustomEvent<LogStepDefaults>).detail ?? {});
      setOpen(true);
    };
    window.addEventListener(LOG_STEP_EVENT, onOpen);
    return () => window.removeEventListener(LOG_STEP_EVENT, onOpen);
  }, []);
  if (!canWrite || defaults === null) return null;
  return (
    <Suspense fallback={null}>
      <LogStepModal projectSlug={slug} open={open} onClose={() => setOpen(false)} defaults={defaults} />
    </Suspense>
  );
}
