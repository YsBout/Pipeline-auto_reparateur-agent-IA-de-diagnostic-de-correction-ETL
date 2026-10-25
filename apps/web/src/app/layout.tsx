import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import Script from "next/script";
import "./globals.css";

import { AppProvider } from "@/components/app-context";
import { ErrorReporter } from "@/components/error-reporter";
import { THEME_SCRIPT } from "@/lib/theme";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Pipeline auto-réparateur",
  description: "Diagnostic et correction automatiques des pipelines ETL",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="fr"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
      // La classe du thème est posée avant l'hydratation par THEME_SCRIPT.
      suppressHydrationWarning
    >
      <body className="min-h-full flex flex-col">
        {/* Thème appliqué avant l'hydratation : pas de flash clair en mode sombre. */}
        <Script id="theme" strategy="beforeInteractive">
          {THEME_SCRIPT}
        </Script>
        <AppProvider>
          <ErrorReporter />
          {children}
        </AppProvider>
      </body>
    </html>
  );
}
