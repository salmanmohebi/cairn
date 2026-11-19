/**
 * The /privacy and /terms pages (PLAN C6). The text comes from GET /api/legal/{page}: the
 * server's CAIRN_PRIVACY_MD / CAIRN_TERMS_MD, or a plain default that names the server and the
 * admin contact. No login needed, so the pages work from the login and invite forms.
 */
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "@/api/client";
import { ErrorBox, Markdown, PageSpinner } from "@/components";
import { CairnMark } from "@/layout/Logo";

export type LegalKind = "privacy" | "terms";
type LegalOut = {
  page: LegalKind;
  title: string;
  markdown: string;
  is_default: boolean;
};

export function LegalPage({ page }: { page: LegalKind }) {
  const q = useQuery({
    queryKey: ["legal", page],
    queryFn: () => api.get<LegalOut>(`/legal/${page}`),
    staleTime: 10 * 60_000,
  });
  const other: { to: string; label: string } = page === "privacy" ? { to: "/terms", label: "Terms of use" } : { to: "/privacy", label: "Privacy" };
  return (
    <div className="w-full max-w-2xl">
      <div className="mb-6 flex items-center gap-3">
        <Link to="/" aria-label="Cairn home">
          <CairnMark size={32} />
        </Link>
        <span className="text-sm text-muted">{q.data?.title ?? (page === "privacy" ? "Privacy" : "Terms of use")}</span>
      </div>
      <div className="rounded-xl border border-line bg-surface p-6 shadow-sm sm:p-8">
        {q.isLoading ? <PageSpinner /> : q.error ? <ErrorBox error={q.error} /> : q.data && <Markdown>{q.data.markdown}</Markdown>}
      </div>
      <p className="mt-4 flex flex-wrap justify-center gap-x-4 gap-y-1 text-sm text-muted">
        <Link to={other.to} className="hover:text-fg hover:underline">
          {other.label}
        </Link>
        <Link to="/" className="hover:text-fg hover:underline">
          Back to Cairn
        </Link>
      </p>
    </div>
  );
}

/** Links to both pages, for page footers and the register and invite forms. */
export { LegalLinks } from "./LegalLinks";
