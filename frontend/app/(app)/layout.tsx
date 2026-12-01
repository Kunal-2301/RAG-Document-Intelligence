import { Suspense, type ReactNode } from "react";

import { AppGate, FullPageLoader } from "@/components/app-gate";

// The authenticated area is rendered in the browser (in-memory access token); the Suspense boundary lets the
// static shell prerender while URL-dependent client hooks resolve at runtime.
export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={<FullPageLoader />}>
      <AppGate>{children}</AppGate>
    </Suspense>
  );
}
