import { Link } from "react-router-dom";
import { api } from "../lib/api";
import type { User } from "../lib/types";
import { Button, Card, PageHeader } from "../components/ui";

const LINKS = [
  ["/insights", "📊", "Insights", "Ranking quality, learned weights, spend, registry"],
  ["/resume", "📄", "Resume", "Upload, parse status, target roles"],
  ["/settings", "⚙️", "Settings", "Deal-breakers, mode, weights"],
  ["/companies", "🏢", "Companies", "Job boards to watch"],
  ["/schedules", "⏰", "Schedules", "When runs happen, Run now"],
] as const;

export default function More({ user, onLogout }: { user: User; onLogout: () => void }) {
  async function logout() {
    await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
    onLogout();
  }
  return (
    <>
      <PageHeader title="More" />
      <Card className="p-0">
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {LINKS.map(([to, icon, title, hint]) => (
            <li key={to}>
              <Link to={to} className="flex items-center gap-3 px-4 py-3">
                <span className="text-xl" aria-hidden>
                  {icon}
                </span>
                <span className="flex-1">
                  <span className="block font-medium">{title}</span>
                  <span className="block text-xs text-slate-500">{hint}</span>
                </span>
                <span className="text-slate-400">›</span>
              </Link>
            </li>
          ))}
        </ul>
      </Card>
      {user.login_required ? (
        <>
          <p className="mt-6 text-center text-sm text-slate-500">Signed in as {user.email}</p>
          <Button className="mt-2 w-full" onClick={logout}>
            Sign out
          </Button>
        </>
      ) : (
        <p className="mt-6 text-center text-sm text-slate-500">
          Laptop mode: no login, only this computer can open JobRadar.
        </p>
      )}
    </>
  );
}
