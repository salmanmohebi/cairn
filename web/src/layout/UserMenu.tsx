import { useQueryClient } from "@tanstack/react-query";
import { BookOpen, Bot, Keyboard, LogOut, Settings } from "lucide-react";
import { useNavigate } from "react-router";
import { api } from "@/api/client";
import { useMe } from "@/api/core";
import { Avatar } from "@/components/ActorBadge";
import { ButtonLink } from "@/components/Button";
import { Menu } from "@/components/Menu";
import { openShortcuts } from "@/components/Shortcuts";
import { useInstance } from "./instance";
import { useTheme } from "./theme";
import { NEXT_THEME, THEME_ICON, THEME_LABEL } from "./ThemeToggle";

/** The account menu: agents and tokens (all projects), account settings, help ("How Cairn works") and the theme. */
export function UserMenu() {
  const { data } = useMe();
  // "Sign up" only when the server says sign-up is open (hidden while loading; PLAN A5)
  const { signupOpen } = useInstance();
  const [theme, setTheme] = useTheme();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const user = data?.user;
  if (!user) {
    return (
      <div className="flex shrink-0 items-center gap-1.5">
        <ButtonLink to="/login" variant="ghost" size="sm">
          Log in
        </ButtonLink>
        {signupOpen && (
          <span className="hidden sm:block">
            <ButtonLink to="/register" variant="primary" size="sm">
              Sign up
            </ButtonLink>
          </span>
        )}
      </div>
    );
  }
  const logout = async () => {
    await api.post("/auth/logout");
    qc.clear();
    navigate("/");
  };
  const NextIcon = THEME_ICON[NEXT_THEME[theme]];
  return (
    <Menu
      label="Account menu"
      className="shrink-0"
      // the initials are decoration: the button's name is "Account menu" (WCAG 2.5.3)
      trigger={
        <span aria-hidden>
          <Avatar name={user.name} size={28} className="ring-2 ring-transparent hover:ring-line" />
        </span>
      }
      items={[
        { heading: user.email },
        { label: "Agents and tokens (all projects)", icon: <Bot size={15} />, to: "/agents" },
        { label: "Account settings", icon: <Settings size={15} />, to: "/settings" },
        { label: "How Cairn works", icon: <BookOpen size={15} />, to: "/guide" },
        { label: "Keyboard shortcuts", icon: <Keyboard size={15} />, onClick: openShortcuts, shortcut: "?" },
        { label: `Use the ${THEME_LABEL[NEXT_THEME[theme]].toLowerCase()}`, icon: <NextIcon size={15} />, onClick: () => setTheme(NEXT_THEME[theme]) },
        { divider: true },
        { label: "Log out", icon: <LogOut size={15} />, onClick: logout },
      ]}
    />
  );
}
