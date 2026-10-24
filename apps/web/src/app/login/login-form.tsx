"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useApp } from "@/components/app-context";
import { ErrorBox, LocaleSelect } from "@/components/shell";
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

  const input =
    "w-full rounded border border-zinc-300 bg-transparent px-3 py-2 dark:border-zinc-700";
  return (
    <main className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-6 px-6 py-16">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">{t.signInTitle}</h1>
        <LocaleSelect />
      </div>
      <p className="text-sm text-zinc-500">{t.appName}</p>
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
            className={input}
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
            className={input}
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        <button
          type="submit"
          disabled={busy || !password}
          className="w-full rounded bg-zinc-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {busy ? t.signingIn : t.signInWithPassword}
        </button>
      </form>
      <div className="space-y-2 text-sm">
        <p className="text-zinc-500">{t.orMagicLink}</p>
        <button
          type="button"
          disabled={busy || !email}
          className="w-full rounded border border-zinc-300 px-3 py-2 disabled:opacity-50 dark:border-zinc-700"
          onClick={() =>
            run(async () => {
              await sendMagicLink(email, `${window.location.origin}/auth/callback`);
              setSent(true);
            })
          }
        >
          {t.sendMagicLink}
        </button>
        {sent && <p className="text-emerald-700">{t.magicLinkSent}</p>}
      </div>
      {error && <ErrorBox message={error} />}
    </main>
  );
}
