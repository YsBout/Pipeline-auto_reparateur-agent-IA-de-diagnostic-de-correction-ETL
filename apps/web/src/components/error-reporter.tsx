"use client";

import { useEffect } from "react";

import { reportError, setErrorTenant } from "@/lib/errors";

import { useApp } from "./app-context";

// Relaie à Sentry les erreurs non rattrapées du navigateur, étiquetées par tenant.
export function ErrorReporter() {
  const { membership } = useApp();

  useEffect(() => {
    setErrorTenant(membership?.tenant.id);
  }, [membership]);

  useEffect(() => {
    const onError = (event: ErrorEvent) => reportError(event.error ?? event.message);
    const onRejection = (event: PromiseRejectionEvent) => reportError(event.reason);
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);
    return () => {
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
    };
  }, []);

  return null;
}
