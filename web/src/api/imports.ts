/** Module H importers over HTTP: GET/POST /api/projects/{slug}/import[/{kind}]. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type Importer = { kind: string; title: string; description: string; options: string[] };
export type ImportItem = { type: string; id: string; title: string; action: "created" | "updated" | "skipped" | string; url: string };
export type ImportResult = {
  kind: string;
  dry_run: boolean;
  created: number;
  updated: number;
  skipped: number;
  warnings: string[];
  items: ImportItem[];
};

export function useImporters(slug: string, enabled = true) {
  return useQuery({
    queryKey: ["project", slug, "importers"],
    queryFn: () => api.get<Importer[]>(`/projects/${slug}/import`),
    enabled: !!slug && enabled,
    staleTime: 5 * 60_000,
  });
}

/** Run an importer with pasted text or an uploaded text file. */
export function useRunImport(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ kind, text, file, options, dryRun }: { kind: string; text?: string; file?: File | null; options?: Record<string, unknown>; dryRun?: boolean }) => {
      const params = { dry_run: dryRun ? "true" : undefined };
      if (file) {
        const form = new FormData();
        form.append("file", file);
        if (options && Object.keys(options).length) form.append("options", JSON.stringify(options));
        const qs = dryRun ? "?dry_run=true" : "";
        return api.upload<ImportResult>(`/projects/${slug}/import/${kind}${qs}`, form);
      }
      return api.post<ImportResult>(`/projects/${slug}/import/${kind}`, { text: text ?? "", options: options ?? {} }, params);
    },
    onSuccess: (r) => {
      if (!r.dry_run) qc.invalidateQueries({ queryKey: ["project", slug] });
    },
  });
}
