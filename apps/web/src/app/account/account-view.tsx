"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, dangerOutline, Field, input, primary, useAction } from "@/components/forms";
import { ActionError, AppShell, ErrorBox } from "@/components/shell";
import { Badge, CardSkeleton, PageHeader } from "@/components/ui";
import { api, unwrap } from "@/lib/api/client";
import { enrollTotp, listFactors, sessionAal, unenrollFactor, verifyTotp } from "@/lib/auth";

export function AccountView() {
  return <AppShell allowUnmet>{() => <Security />}</AppShell>;
}

// Sécurité du compte (F-02) : double authentification par application (TOTP).
// Désactiver son propre compte : toutes les adhésions sont suspendues, jusqu'à ce qu'un
// administrateur réactive le compte. Le dernier propriétaire d'un tenant ne peut pas le faire.
function DeactivateAccount() {
  const { t, signOut } = useApp();
  const router = useRouter();
  const action = useAction();
  return (
    <Card title={t.deactivateAccountTitle}>
      <p className="text-sm text-muted">{t.deactivateAccountHelp}</p>
      <button
        type="button"
        className={dangerOutline}
        disabled={action.busy}
        onClick={() => {
          if (!window.confirm(t.deactivateAccountConfirm)) return;
          action.run(async () => {
            unwrap(await api.POST("/v1/me/deactivate"));
            await signOut();
            router.replace("/login");
          });
        }}
      >
        {t.deactivateAccount}
      </button>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function Security() {
  const { t, session, reloadMe } = useApp();
  const { data, error, reload } = useResource(() => listFactors(), [session?.accessToken]);
  const [enrolling, setEnrolling] = useState<{ id: string; qrCode: string; secret: string } | null>(null);
  const [code, setCode] = useState("");
  const action = useAction();
  const aal = sessionAal(session ?? null);

  const verify = (factorId: string) =>
    action.run(async () => {
      await verifyTotp(factorId, code.trim());
      setEnrolling(null);
      setCode("");
      reload();
      reloadMe();
    });

  return (
    <div className="max-w-2xl space-y-6">
      <PageHeader title={t.accountSecurity} />
      <Card title={t.mfaTitle}>
        <p className="text-sm text-muted">{t.mfaHelp}</p>
        <p className="text-sm">
          {t.mfaCurrentSession}{" "}
          <Badge tone={aal === "aal2" ? "good" : "neutral"} dot>
            {aal === "aal2" ? t.mfaSessionStrong : t.mfaSessionBasic}
          </Badge>
        </p>
        {error && <ErrorBox message={error} onRetry={reload} />}
        {!data && !error && <CardSkeleton />}
        {data && data.filter((f) => f.status === "verified").length > 0 && (
          <ul className="divide-y divide-line rounded-xl border text-sm">
            {data
              .filter((f) => f.status === "verified")
              .map((factor) => (
                <li key={factor.id} className="flex items-center gap-3 px-3 py-2">
                  <span className="flex-1">{factor.friendly_name || t.mfaApp}</span>
                  {aal === "aal2" ? (
                    <button
                      type="button"
                      className={button}
                      disabled={action.busy}
                      onClick={() =>
                        action.run(async () => {
                          await unenrollFactor(factor.id);
                          reload();
                        })
                      }
                    >
                      {t.remove}
                    </button>
                  ) : (
                    <form
                      className="flex items-center gap-2"
                      onSubmit={(event) => {
                        event.preventDefault();
                        verify(factor.id);
                      }}
                    >
                      <input
                        className={`${input} w-28`}
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        placeholder="123456"
                        value={code}
                        onChange={(e) => setCode(e.target.value)}
                      />
                      <button type="submit" className={primary} disabled={action.busy || code.length < 6}>
                        {t.mfaVerify}
                      </button>
                    </form>
                  )}
                </li>
              ))}
          </ul>
        )}
        {data && !data.some((f) => f.status === "verified") && !enrolling && (
          <button
            type="button"
            className={primary}
            disabled={action.busy}
            onClick={() =>
              action.run(async () => {
                // Un facteur commencé mais jamais vérifié bloquerait le nom : on le retire.
                for (const factor of data.filter((f) => f.status !== "verified")) await unenrollFactor(factor.id);
                setEnrolling(await enrollTotp(`Pipeline auto-réparateur ${new Date().toISOString().slice(0, 10)}`));
              })
            }
          >
            {t.mfaEnable}
          </button>
        )}
        {enrolling && (
          <form
            className="space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              verify(enrolling.id);
            }}
          >
            <p className="text-sm">{t.mfaScan}</p>
            {/* QR code SVG fourni par Supabase Auth, en data URL. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={enrolling.qrCode} alt={t.mfaQrAlt} className="size-44 rounded-lg bg-white p-2" />
            <p className="text-xs text-muted">
              {t.mfaSecret} : <code className="break-all">{enrolling.secret}</code>
            </p>
            <Field label={t.mfaCode}>
              <input
                className={`${input} w-40`}
                inputMode="numeric"
                autoComplete="one-time-code"
                required
                value={code}
                onChange={(e) => setCode(e.target.value)}
              />
            </Field>
            <button type="submit" className={primary} disabled={action.busy || code.length < 6}>
              {t.mfaVerify}
            </button>
          </form>
        )}
        {action.error !== null && <ActionError error={action.error} />}
      </Card>
      <DeactivateAccount />
    </div>
  );
}
