import { CircleHelp, Menu as MenuIcon, Search } from "lucide-react";
import { Link } from "react-router";
import { useMe } from "@/api/core";
import { NotificationsBell } from "@/components/NotificationsBell";
import { Logo } from "./Logo";
import { openCommandPalette } from "./palette";
import { ProjectSwitcher } from "./ProjectSwitcher";
import { ThemeToggle } from "./ThemeToggle";
import { UserMenu } from "./UserMenu";

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

/**
 * The bar at the top of every page. On phones (below `sm`) it keeps only what fits in 390 px:
 * help and the theme switch move into the account menu, the word "Cairn" is hidden and the
 * project name is cut short (PLAN A12).
 */
export function TopBar({ onMenu }: { onMenu?: () => void }) {
  const { data: me } = useMe();
  const loggedIn = !!me?.user;
  return (
    <header className="sticky top-0 z-30 flex h-14 w-full max-w-full min-w-0 items-center gap-1 border-b border-line bg-surface/90 px-3 backdrop-blur sm:gap-2 sm:px-4">
      {onMenu && (
        <button type="button" onClick={onMenu} className="shrink-0 rounded-md p-2 text-muted hover:bg-subtle lg:hidden" aria-label="Open navigation">
          <MenuIcon size={18} />
        </button>
      )}
      <Logo />
      {loggedIn && (
        <>
          <span className="mx-1 hidden h-5 w-px shrink-0 bg-line sm:block" aria-hidden />
          <ProjectSwitcher />
        </>
      )}
      <div className="min-w-0 flex-1" />
      <button
        type="button"
        onClick={openCommandPalette}
        className="flex h-8 shrink-0 items-center gap-2 rounded-md border border-line bg-bg px-2.5 text-sm text-muted hover:text-fg sm:w-56"
        aria-label="Search"
      >
        <Search size={15} aria-hidden />
        <span className="hidden flex-1 text-left sm:inline">Search…</span>
        <kbd className="hidden rounded border border-line px-1 text-xs sm:inline">{isMac ? "⌘K" : "Ctrl K"}</kbd>
      </button>
      <Link to="/guide" className="hidden shrink-0 rounded-md p-2 text-muted hover:bg-subtle hover:text-fg sm:block" aria-label="How Cairn works" title="How Cairn works">
        <CircleHelp size={18} aria-hidden />
      </Link>
      {loggedIn && <NotificationsBell />}
      {/* logged in: on phones the theme switch is in the account menu */}
      <ThemeToggle className={loggedIn ? "hidden shrink-0 sm:block" : "shrink-0"} />
      <UserMenu />
    </header>
  );
}
