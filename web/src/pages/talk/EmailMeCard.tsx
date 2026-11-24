/**
 * Account settings › "E-mail me" (M6): Off / Daily / Right away. Only your own unread Inbox
 * items that need you are sent; what you already read in the app is skipped. Shown only when the
 * server can send e-mail (CAIRN_SMTP_HOST); otherwise it renders nothing.
 * Backend: GET/PUT /api/notifications/email (src/cairn/api/social.py, src/cairn/mail.py).
 */
import { useEmailPrefs, useSetEmailPrefs, type EmailMode } from "@/api/inbox";
import { Card, ErrorBox } from "@/components";
import { Segmented } from "@/layout/LiteParts";

const HELP: Record<EmailMode, string> = {
  off: "No e-mail. Your Inbox in Cairn still collects everything.",
  daily: "One e-mail in the morning with what still needs you.",
  now: "An e-mail a few minutes after something needs you, in work hours only.",
};

export function EmailMeCard() {
  const prefs = useEmailPrefs();
  const set = useSetEmailPrefs();
  if (!prefs.data?.available) return null;
  const mode = prefs.data.mode;
  return (
    <div id="email">
      <Card title="E-mail me">
        <Segmented<EmailMode>
          label="E-mail me"
          value={mode}
          onChange={(m) => set.mutate(m)}
          options={[
            { value: "off", label: "Off" },
            { value: "daily", label: "Daily" },
            { value: "now", label: "Right away" },
          ]}
        />
        <p className="mt-2 text-sm text-muted">
          {HELP[mode]} Only mentions, assignments, check requests, replies and failed runs; never things you already read.
        </p>
        <ErrorBox error={set.error} className="mt-2" />
      </Card>
    </div>
  );
}
