import { useEffect } from "react";
import { Outlet, useLocation, useNavigate } from "react-router";
import { CommandPalette } from "./components/CommandPalette";

/** Root element: global listeners and the command palette. */
export default function App() {
  const navigate = useNavigate();
  const location = useLocation();
  useEffect(() => {
    // A write failed with 401 (session expired or never logged in): go to the login page.
    const onUnauthorized = () => {
      if (location.pathname === "/login") return;
      navigate(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
    };
    window.addEventListener("cairn:unauthorized", onUnauthorized);
    return () => window.removeEventListener("cairn:unauthorized", onUnauthorized);
  }, [navigate, location]);
  useEffect(() => {
    if (!location.pathname.startsWith("/p/")) document.title = "Cairn";
  }, [location.pathname]);
  return (
    <>
      <Outlet />
      <CommandPalette />
    </>
  );
}
