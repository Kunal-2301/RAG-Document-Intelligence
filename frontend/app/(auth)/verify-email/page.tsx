import { Suspense } from "react";

import { VerifyEmail } from "@/components/auth-forms";

export default function Page() {
  return (
    <Suspense fallback={<div className="h-64" aria-busy="true" />}>
      <VerifyEmail />
    </Suspense>
  );
}
