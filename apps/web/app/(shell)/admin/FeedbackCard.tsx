import { formatAgo } from "@/lib/format";
import { agent } from "@/lib/server/agent";
import type { AdminFeedback } from "@/lib/types";
import { Card, CardHeader } from "@/lib/ui/Card";

const th = "border-b border-line px-2 py-1.5 text-left font-semibold";
const td = "border-b border-line px-2 py-1.5 align-top";

/** 15 Dec (M46): the latest messages from the Feedback button, newest first. The page has already checked
 *  the admin (and the agent checks again); a failure here shows a line rather than taking the page down. */
export async function FeedbackCard() {
  let items: AdminFeedback[] | null = null;
  try {
    items = (await agent.adminFeedback()).items;
  } catch {
    items = null;
  }
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="admin-feedback">
      <CardHeader id="admin-feedback" title="Feedback" description="The latest 50 messages from the Feedback button, newest first." />
      {items === null ? (
        <p className="mt-3 text-small text-ink-2">Feedback couldn&apos;t be read just now.</p>
      ) : items.length ? (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[640px] text-small">
            <thead>
              <tr>
                <th className={th}>When</th>
                <th className={th}>Who</th>
                <th className={th}>Page</th>
                <th className={`${th} text-right`}>Rating</th>
                <th className={th}>Message</th>
              </tr>
            </thead>
            <tbody>
              {items.map((f) => (
                <tr key={f.id}>
                  <td className={`${td} whitespace-nowrap`}>{formatAgo(f.at)}</td>
                  <td className={td}>
                    {f.email ?? <span className="text-ink-2">no email</span>}
                    <div className="font-mono text-[12px] text-ink-2">{f.account}</div>
                  </td>
                  <td className={`${td} font-mono text-[12px]`}>{f.page ?? ""}</td>
                  <td className={`${td} text-right tabular-nums`}>{f.rating ?? ""}</td>
                  <td className={`${td} whitespace-pre-wrap`}>{f.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="mt-3 text-small text-ink-2">No feedback yet.</p>
      )}
    </Card>
  );
}
