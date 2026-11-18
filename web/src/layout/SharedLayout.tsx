import { Suspense } from "react";
import { Outlet } from "react-router";
import { PageSpinner } from "@/components/Spinner";

/**
 * Minimal layout for share links (/s/:token): no top bar, no sidebar, no search, no feed.
 * People who open it may not have an account. The page (module L) shows the project name.
 */
export function SharedLayout() {
  return (
    <div className="min-h-screen bg-bg">
      <main className="px-4 py-8 sm:px-6">
        <div className="mx-auto max-w-5xl">
          <Suspense fallback={<PageSpinner />}>
            <Outlet />
          </Suspense>
        </div>
      </main>
    </div>
  );
}
