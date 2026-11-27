import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/hooks";
import {
  currentSubscription,
  isIosBrowserTab,
  pushSupported,
  runningStandalone,
  subscribe,
  unsubscribe,
} from "../lib/push";
import type { Notifications, PushConfig, Settings } from "../lib/types";
import { Button, Card, ErrorBox, Toggle, inputClass } from "./ui";

/** Push on this device + when to notify. Saved on its own (it doesn't re-check jobs). */
export function NotificationSettings({ initial }: { initial: Notifications }) {
  const config = useApi<PushConfig>("/api/push/config");
  const [prefs, setPrefs] = useState<Notifications>(initial);
  const [subscribed, setSubscribed] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const supported = pushSupported();
  const iosTab = isIosBrowserTab(navigator.userAgent, supported && runningStandalone());

  useEffect(() => {
    currentSubscription()
      .then((sub) => setSubscribed(sub !== null))
      .catch(() => setSubscribed(false));
  }, []);

  async function run(action: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      setMessage(await action());
      config.reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const turnOn = () =>
    run(async () => {
      await subscribe(config.data!.public_key);
      setSubscribed(true);
      return "This device will get notifications.";
    });
  const turnOff = () =>
    run(async () => {
      await unsubscribe();
      setSubscribed(false);
      return "Notifications are off on this device.";
    });
  const test = () =>
    run(async () => {
      const r = await api<{ sent: number }>("/api/push/test", { method: "POST" });
      return `Sent to ${r.sent} device${r.sent === 1 ? "" : "s"}.`;
    });
  const save = () =>
    run(async () => {
      const saved = await api<Settings>("/api/settings", {
        method: "PATCH",
        json: { notifications: prefs },
      });
      setPrefs(saved.notifications);
      return "Notification settings saved.";
    });

  return (
    <Card className="mt-4">
      <h2 className="mb-1 font-semibold">Notifications</h2>
      <p className="mb-2 text-xs text-slate-500">
        After each run: “N new strong matches”. Tapping it opens the feed.
      </p>
      {iosTab ? (
        <p className="mb-2 rounded-xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
          On iPhone, notifications need iOS 16.4+ and the app installed: in Safari tap Share →{" "}
          <b>Add to Home Screen</b>, open JobRadar from the Home Screen, then come back here.
        </p>
      ) : !supported ? (
        <p className="mb-2 text-sm text-slate-500">This browser can't receive web push.</p>
      ) : config.data && !config.data.configured ? (
        <p className="mb-2 text-sm text-slate-500">
          The server has no push keys yet: run <code>python -m app.cli generate-vapid</code> and
          put the keys in <code>.env</code>.
        </p>
      ) : (
        <div className="mb-2 flex flex-wrap items-center gap-2">
          {subscribed ? (
            <Button onClick={turnOff} disabled={busy}>
              Turn off on this device
            </Button>
          ) : (
            <Button variant="primary" onClick={turnOn} disabled={busy || !config.data}>
              Turn on for this device
            </Button>
          )}
          <Button variant="ghost" onClick={test} disabled={busy || !config.data?.subscriptions}>
            Send a test
          </Button>
          <span className="text-xs text-slate-500">
            {config.data?.subscriptions ?? 0} device(s) subscribed
          </span>
        </div>
      )}
      <Toggle label="Notify after runs" checked={prefs.enabled} onChange={(v) => setPrefs({ ...prefs, enabled: v })} />
      <Toggle
        label="Also count Possible matches"
        checked={prefs.include_possible}
        onChange={(v) => setPrefs({ ...prefs, include_possible: v })}
      />
      <Toggle
        label="Quiet hours (held until they end)"
        checked={prefs.quiet_hours}
        onChange={(v) => setPrefs({ ...prefs, quiet_hours: v })}
      />
      {prefs.quiet_hours && (
        <div className="mt-1 grid grid-cols-3 gap-2">
          <input
            className={inputClass}
            type="time"
            aria-label="Quiet from"
            value={prefs.quiet_start}
            onChange={(e) => setPrefs({ ...prefs, quiet_start: e.target.value })}
          />
          <input
            className={inputClass}
            type="time"
            aria-label="Quiet until"
            value={prefs.quiet_end}
            onChange={(e) => setPrefs({ ...prefs, quiet_end: e.target.value })}
          />
          <input
            className={inputClass}
            aria-label="Time zone"
            value={prefs.timezone}
            onChange={(e) => setPrefs({ ...prefs, timezone: e.target.value })}
          />
        </div>
      )}
      <ErrorBox message={error} />
      <div className="mt-2 flex items-center gap-3">
        <Button onClick={save} disabled={busy}>
          Save notifications
        </Button>
        {message && <span className="text-sm text-slate-500">{message}</span>}
      </div>
    </Card>
  );
}
