import { Suspense } from "react";
import { Outlet } from "react-router";
import { PageSpinner } from "@/components/Spinner";
import { ShortcutsHost } from "@/components/Shortcuts";
import { UndoToastHost } from "@/components/UndoToast";
import { LegalLinks } from "@/pages/legal/LegalLinks";
import { MAIN_ID, SkipLink } from "./SkipLink";
import { TopBar } from "./TopBar";

/** Layout for pages outside a project (projects list, explore, inbox, settings). */
export function AppLayout() {
  return (
    <div className="min-h-screen bg-bg">
      <SkipLink />
      <TopBar />
      <main id={MAIN_ID} tabIndex={-1} className="px-4 py-8 outline-none sm:px-6">
        <div className="mx-auto max-w-5xl">
          <Suspense fallback={<PageSpinner />}>
            <Outlet />
          </Suspense>
        </div>
      </main>
      <ShortcutsHost />
      <UndoToastHost />
    </div>
  );
}

/** Centered card layout for login and sign up. */
export function AuthLayout() {
  return (
    <>
      <SkipLink />
      <main id={MAIN_ID} tabIndex={-1} className="flex min-h-screen flex-col items-center justify-center bg-bg px-4 py-12 outline-none">
        <Suspense fallback={<PageSpinner />}>
          <Outlet />
        </Suspense>
        <LegalLinks className="mt-8 text-meta text-muted" />
      </main>
    </>
  );
}
