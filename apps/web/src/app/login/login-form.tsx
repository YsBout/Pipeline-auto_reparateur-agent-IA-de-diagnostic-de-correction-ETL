"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useApp } from "@/components/app-context";
import { button, input, primary } from "@/components/forms";
import { ErrorBox, LocaleSelect, Logo } from "@/components/shell";
import { ThemeToggle } from "@/components/theme";
import { AuthError, sendMagicLink, signInWithPassword } from "@/lib/auth";
import { hasPendingInvitation } from "@/lib/invitation";

export function LoginForm() {
  const { t, session } = useApp();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);

  useEffect(() => {
    // Une invitation attend la connexion : on y retourne pour l'accepter.
    if (session) router.replace(hasPendingInvitation() ? "/invitations/accept" : "/");
  }, [session, router]);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof AuthError ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="relative flex flex-1 items-center justify-center bg-gradient-to-b from-brand-soft/60 to-background px-4 py-16">
      <div className="absolute right-4 top-4 flex items-center gap-2">
        <ThemeToggle />
        <LocaleSelect />
      </div>
      <div className="w-full max-w-sm space-y-6 rounded-2xl border bg-surface p-8 shadow-xl shadow-indigo-500/5">
        <div className="space-y-3">
          <Logo />
          <h1 className="text-2xl font-semibold tracking-tight">{t.signInTitle}</h1>
          <p className="text-sm text-muted">{t.appName}</p>
        </div>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            run(() => signInWithPassword(email, password));
          }}
        >
          <label className="block space-y-1 text-sm">
            <span>{t.email}</span>
            <input
              className={`${input} w-full`}
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label className="block space-y-1 text-sm">
            <span>{t.password}</span>
            <input
              className={`${input} w-full`}
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          <button
            type="submit"
            disabled={busy || !password}
            className={`${primary} w-full py-2`}
          >
            {busy ? t.signingIn : t.signInWithPassword}
          </button>
        </form>
        <div className="space-y-2 text-sm">
          <p className="text-muted">{t.orMagicLink}</p>
          <button
            type="button"
            disabled={busy || !email}
            className={`${button} w-full py-2`}
            onClick={() =>
              run(async () => {
                await sendMagicLink(email, `${window.location.origin}/auth/callback`);
                setSent(true);
              })
            }
          >
            {t.sendMagicLink}
          </button>
          {sent && <p className="text-emerald-700 dark:text-emerald-300">{t.magicLinkSent}</p>}
        </div>
        {error && <ErrorBox message={error} />}
      </div>
    </main>
  );
}
