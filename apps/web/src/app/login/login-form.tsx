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

import { RepairLoop } from "./repair-loop";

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
  const [method, setMethod] = useState<"password" | "link">("password");
  const [ssoOpen, setSsoOpen] = useState(false);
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
      <Frame title={t.mfaTitle} intro={t.mfaPrompt}>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            run(() => verifyTotp(factor.id, code.trim()));
          }}
        >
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

  const domainHint = email.split("@")[1] ?? "";
  return (
    <Frame title={t.signInTitle} intro={t.loginTagline}>
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (method === "password") run(() => signInWithPassword(email, password));
          else
            run(async () => {
              await sendMagicLink(email, callback());
              setSent(true);
            });
        }}
      >
        <label className="block space-y-1.5 text-sm">
          <span className="block font-medium">{t.email}</span>
          <input
            className={`${input} w-full py-2`}
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              setSent(false);
            }}
          />
        </label>
        <div className="grid grid-cols-2 rounded-lg border bg-surface-muted/60 p-0.5 text-sm" role="tablist" aria-label={t.signInTitle}>
          {(
            [
              ["password", t.methodPassword],
              ["link", t.methodLink],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={method === value}
              onClick={() => {
                setMethod(value);
                setError(null);
              }}
              className={`rounded-md px-3 py-1.5 transition-colors ${
                method === value ? "bg-surface font-medium shadow-sm" : "text-muted hover:text-foreground"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {method === "password" ? (
          <label className="block space-y-1.5 text-sm">
            <span className="block font-medium">{t.password}</span>
            <input
              className={`${input} w-full py-2`}
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
        ) : (
          <p className="text-sm text-muted">{t.magicLinkHelp}</p>
        )}
        <button type="submit" disabled={busy} className={`${primary} w-full py-2`}>
          {busy ? t.signingIn : method === "password" ? t.signInWithPassword : t.sendMagicLink}
        </button>
        {sent && method === "link" && (
          <p className="text-sm text-emerald-700 dark:text-emerald-300" role="status">
            {t.magicLinkSent}
          </p>
        )}
      </form>
      {error && <ErrorBox message={error} />}
      <div className="border-t pt-4 text-sm">
        {!ssoOpen ? (
          <button type="button" className="text-muted transition-colors hover:text-foreground" onClick={() => setSsoOpen(true)}>
            {t.ssoTitle} <span aria-hidden="true">→</span>
          </button>
        ) : (
          <form
            className="space-y-2"
            onSubmit={(event) => {
              event.preventDefault();
              run(async () => {
                window.location.assign(await signInWithSso(domain.trim() || domainHint, callback()));
              });
            }}
          >
            <label className="block space-y-1.5">
              <span className="block font-medium">{t.ssoTitle}</span>
              <span className="flex gap-2">
                <input
                  className={`${input} min-w-0 flex-1`}
                  placeholder={domainHint || "entreprise.fr"}
                  aria-label={t.ssoDomain}
                  autoFocus
                  value={domain}
                  onChange={(e) => setDomain(e.target.value)}
                />
                <button type="submit" className={button} disabled={busy || !(domain.trim() || domainHint)}>
                  {t.ssoUseDomain}
                </button>
              </span>
            </label>
            {OAUTH_PROVIDERS.map((provider) => (
              <a key={provider} className={`${button} w-full justify-center py-2`} href={oauthUrl(provider, callback())}>
                {t.ssoProvider.replace("{provider}", provider)}
              </a>
            ))}
          </form>
        )}
      </div>
    </Frame>
  );
}

// Écran partagé : le formulaire à gauche, une réparation à droite. Le produit se montre avant
// même la connexion ; la seule couleur de l'écran marque la Pull Request à valider.
function Frame({ title, intro, children }: { title: string; intro?: string; children: ReactNode }) {
  const { t } = useApp();
  return (
    <main className="grid min-h-dvh flex-1 bg-background lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <section className="flex flex-col px-6 py-6 sm:px-10">
        <header className="flex items-center gap-3">
          <Logo />
          <span className="text-sm font-medium max-[420px]:hidden">{t.appName}</span>
          <span className="ml-auto flex items-center gap-2">
            <ThemeToggle />
            <LocaleSelect />
          </span>
        </header>
        <div className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center space-y-6 py-12">
          <div className="space-y-2">
            <h1 className="text-2xl font-medium tracking-tight">{title}</h1>
            {intro && <p className="text-sm text-muted">{intro}</p>}
          </div>
          {children}
        </div>
      </section>
      <aside className="hidden border-l bg-surface-muted/50 lg:flex lg:items-center lg:justify-center lg:p-12">
        <RepairLoop />
      </aside>
    </main>
  );
}
