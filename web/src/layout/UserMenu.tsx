import { useQueryClient } from "@tanstack/react-query";
import { BookOpen, Bot, Inbox, LogOut, Settings } from "lucide-react";
import { useNavigate } from "react-router";
import { api } from "@/api/client";
import { useAuthOptions, useMe } from "@/api/core";
import { Avatar } from "@/components/ActorBadge";
import { ButtonLink } from "@/components/Button";
import { Menu } from "@/components/Menu";

export function UserMenu() {
  const { data } = useMe();
  const signupOpen = useAuthOptions().data?.signup_open ?? false;
  const qc = useQueryClient();
  const navigate = useNavigate();
  const user = data?.user;
  if (!user) {
    return (
      <div className="flex items-center gap-1.5">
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
  return (
    <Menu
      label="Account menu"
      trigger={<Avatar name={user.name} size={28} className="ring-2 ring-transparent hover:ring-line" />}
      items={[
        { heading: user.email },
        { label: "Inbox", icon: <Inbox size={15} />, to: "/inbox" },
        { label: "My agents", icon: <Bot size={15} />, to: "/agents" },
        { label: "Account settings", icon: <Settings size={15} />, to: "/settings" },
        { label: "How Cairn works", icon: <BookOpen size={15} />, to: "/guide" },
        { divider: true },
        { label: "Log out", icon: <LogOut size={15} />, onClick: logout },
      ]}
    />
  );
}
