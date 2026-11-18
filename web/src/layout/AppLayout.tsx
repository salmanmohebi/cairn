import { Suspense } from "react";
import { Outlet } from "react-router";
import { PageSpinner } from "@/components/Spinner";
import { TopBar } from "./TopBar";

/** Layout for pages outside a project (projects list, explore, inbox, settings). */
export function AppLayout() {
  return (
    <div className="min-h-screen bg-bg">
      <TopBar />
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

/** Centered card layout for login and sign up. */
export function AuthLayout() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-bg px-4 py-12">
      <Suspense fallback={<PageSpinner />}>
        <Outlet />
      </Suspense>
    </div>
  );
}
