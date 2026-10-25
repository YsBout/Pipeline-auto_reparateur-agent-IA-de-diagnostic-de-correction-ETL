"use client";

import { useRouter } from "next/navigation";
import { type ReactNode, useEffect, useState } from "react";

import { useApp } from "@/components/app-context";
import { button, input, primary } from "@/components/forms";
import { ErrorBox, LocaleSelect, Logo } from "@/components/shell";
import { ThemeToggle } from "@/components/theme";
import {
  AuthError,
  type Factor,
  OAUTH_PROVIDERS,
  oauthUrl,
  sendMagicLink,
  sessionAal,
  signInWithPassword,
  signInWithSso,
  verifiedFactor,
  verifyTotp,
} from "@/lib/auth";
import { hasPendingInvitation } from "@/lib/invitation";

export function LoginForm() {
  const { t, session } = useApp();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  // Double authentification : facteur à vérifier avant d'entrer (F-02).
  const [factor, setFactor] = useState<Factor | null>(null);
  const [code, setCode] = useState("");
  const [domain, setDomain] = useState("");
  const aal = sessionAal(session ?? null);

  useEffect(() => {
    if (!session) return;
    const done = () => router.replace(hasPendingInvitation() ? "/invitations/accept" : "/");
    if (aal === "aal2") {
      done();
      return;
    }
    let cancelled = false;
    verifiedFactor()
      .then((found) => {
        if (cancelled) return;
        if (found) setFactor(found);
        // Une invitation attend la connexion : on y retourne pour l'accepter.
        else done();
      })
      .catch(() => !cancelled && done());
    return () => {
      cancelled = true;
    };
  }, [session, aal, router]);

  const callback = () => `${window.location.origin}/auth/callback`;

  if (session && factor)
    return (
      <Frame title={t.mfaTitle}>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            run(() => verifyTotp(factor.id, code.trim()));
          }}
        >
          <p className="text-sm text-muted">{t.mfaPrompt}</p>
          <input
            className={`${input} w-full text-center font-mono text-lg tracking-widest`}
            inputMode="numeric"
            autoComplete="one-time-code"
            autoFocus
            required
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
          <button type="submit" disabled={busy || code.trim().length < 6} className={`${primary} w-full py-2`}>
            {t.mfaVerify}
          </button>
        </form>
        {error && <ErrorBox message={error} />}
      </Frame>
    );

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
    <Frame title={t.signInTitle}>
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
        <form
          className="space-y-2 border-t pt-4 text-sm"
          onSubmit={(event) => {
            event.preventDefault();
            run(async () => {
              const target = domain.trim() || email.split("@")[1] || "";
              window.location.assign(await signInWithSso(target, callback()));
            });
          }}
        >
          <p className="text-muted">{t.ssoTitle}</p>
          <div className="flex gap-2">
            <input
              className={`${input} min-w-0 flex-1`}
              placeholder={email.split("@")[1] || "entreprise.fr"}
              aria-label={t.ssoDomain}
              value={domain}
              onChange={(e) => setDomain(e.target.value)}
            />
            <button type="submit" className={button} disabled={busy || !(domain.trim() || email.includes("@"))}>
              {t.ssoSignIn}
            </button>
          </div>
          {OAUTH_PROVIDERS.map((provider) => (
            <a key={provider} className={`${button} w-full justify-center py-2`} href={oauthUrl(provider, callback())}>
              {t.ssoProvider.replace("{provider}", provider)}
            </a>
          ))}
        </form>
        {error && <ErrorBox message={error} />}
    </Frame>
  );
}

function Frame({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useApp();
  return (
    <main className="relative flex flex-1 items-center justify-center bg-gradient-to-b from-brand-soft/60 to-background px-4 py-16">
      <div className="absolute right-4 top-4 flex items-center gap-2">
        <ThemeToggle />
        <LocaleSelect />
      </div>
      <div className="w-full max-w-sm space-y-6 rounded-2xl border bg-surface p-8 shadow-xl shadow-indigo-500/5">
        <div className="space-y-3">
          <Logo />
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          <p className="text-sm text-muted">{t.appName}</p>
        </div>
        {children}
      </div>
    </main>
  );
}
