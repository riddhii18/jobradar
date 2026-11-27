import { useEffect, useState } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { api, setUnauthorizedHandler } from "./lib/api";
import type { User } from "./lib/types";
import { Spinner } from "./components/ui";
import Companies from "./pages/Companies";
import Feed from "./pages/Feed";
import Insights from "./pages/Insights";
import Interview from "./pages/Interview";
import JobDetail from "./pages/JobDetail";
import LinkedIn from "./pages/LinkedIn";
import Login from "./pages/Login";
import More from "./pages/More";
import ResumePage from "./pages/Resume";
import Runs from "./pages/Runs";
import Schedules from "./pages/Schedules";
import SettingsPage from "./pages/Settings";

const TABS = [
  ["/", "Feed", "🏠"],
  ["/add", "LinkedIn", "💼"],
  ["/runs", "Runs", "📈"],
  ["/interview", "Interview", "🎤"],
  ["/more", "More", "☰"],
] as const;

function TabBar() {
  return (
    <nav
      className="fixed inset-x-0 bottom-0 z-10 border-t border-slate-200 bg-white/90 backdrop-blur dark:border-slate-800 dark:bg-slate-950/90"
      style={{ paddingBottom: "env(safe-area-inset-bottom)" }}
    >
      <ul className="mx-auto flex max-w-2xl">
        {TABS.map(([to, label, icon]) => (
          <li key={to} className="flex-1">
            <NavLink
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                `flex flex-col items-center py-2 text-xs ${
                  isActive ? "text-sky-600 dark:text-sky-400" : "text-slate-500"
                }`
              }
            >
              <span className="text-lg leading-none" aria-hidden>
                {icon}
              </span>
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export default function App() {
  // undefined = still checking the session cookie, null = logged out.
  const [user, setUser] = useState<User | null | undefined>(undefined);

  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    api<User>("/api/auth/me")
      .then(setUser)
      .catch(() => setUser(null));
  }, []);

  if (user === undefined) return <Spinner />;
  if (user === null) return <Login onLogin={setUser} />;

  return (
    <BrowserRouter>
      <main
        className="mx-auto max-w-2xl px-4 pb-24"
        style={{ paddingTop: "max(1rem, env(safe-area-inset-top))" }}
      >
        <Routes>
          <Route path="/" element={<Feed />} />
          <Route path="/jobs/:id" element={<JobDetail />} />
          <Route path="/add" element={<LinkedIn />} />
          <Route path="/runs" element={<Runs />} />
          <Route path="/interview" element={<Interview />} />
          <Route path="/more" element={<More user={user} onLogout={() => setUser(null)} />} />
          <Route path="/resume" element={<ResumePage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/companies" element={<Companies />} />
          <Route path="/schedules" element={<Schedules />} />
          <Route path="/insights" element={<Insights />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
      <TabBar />
    </BrowserRouter>
  );
}
