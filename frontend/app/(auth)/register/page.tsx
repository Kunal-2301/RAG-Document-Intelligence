import { Suspense } from "react";

import { RegisterForm } from "@/components/auth-forms";

export default function Page() {
  return (
    <Suspense fallback={<div className="h-64" aria-busy="true" />}>
      <RegisterForm />
    </Suspense>
  );
}
