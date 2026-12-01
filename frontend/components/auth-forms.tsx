"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { Field } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { errorMessage } from "@/lib/format";

export const passwordSchema = z
  .string()
  .min(10, "At least 10 characters")
  .max(256)
  .refine(
    (p) => [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((r) => r.test(p)).length >= 3,
    "Use at least three of: lowercase, uppercase, digits, symbols",
  );

function safeNext(n: string | null) {
  return n && n.startsWith("/") && !n.startsWith("//") ? n : "/dashboard";
}

function useRedirectIfAuthenticated() {
  const { status } = useAuth();
  const router = useRouter();
  const sp = useSearchParams();
  useEffect(() => {
    if (status === "authenticated") router.replace(safeNext(sp.get("next")));
  }, [status, router, sp]);
}

const loginSchema = z.object({ email: z.string().email("Enter a valid email"), password: z.string().min(1, "Required") });

export function LoginForm() {
  const { login } = useAuth();
  const router = useRouter();
  const sp = useSearchParams();
  useRedirectIfAuthenticated();
  const f = useForm<z.infer<typeof loginSchema>>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });
  const [error, setError] = useState<string | null>(null);
  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={f.handleSubmit(async (v) => {
        setError(null);
        try {
          await login(v.email, v.password);
          router.replace(safeNext(sp.get("next")));
        } catch (e) {
          setError(e instanceof ApiError && e.status === 429 ? "Too many attempts. Wait a minute and try again." : errorMessage(e));
        }
      })}
    >
      <div>
        <h1 className="text-lg font-semibold">Sign in</h1>
        <p className="text-sm text-muted-foreground">Welcome back to your knowledge workspace.</p>
      </div>
      <Field label="Email" htmlFor="email" error={f.formState.errors.email?.message}>
        <Input id="email" type="email" autoComplete="email" {...f.register("email")} aria-invalid={!!f.formState.errors.email} />
      </Field>
      <Field label="Password" htmlFor="password" error={f.formState.errors.password?.message}>
        <Input id="password" type="password" autoComplete="current-password" {...f.register("password")} aria-invalid={!!f.formState.errors.password} />
      </Field>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <Button type="submit" className="w-full" disabled={f.formState.isSubmitting}>
        {f.formState.isSubmitting && <Loader2 className="size-4 animate-spin" />} Sign in
      </Button>
      <div className="flex justify-between text-sm">
        <Link href="/forgot-password" className="text-muted-foreground hover:text-foreground">Forgot password?</Link>
        <Link href="/register" className="font-medium text-primary">Create account</Link>
      </div>
    </form>
  );
}

const registerSchema = z.object({
  full_name: z.string().max(200),
  email: z.string().email("Enter a valid email"),
  password: passwordSchema,
});

export function RegisterForm() {
  const { register } = useAuth();
  const router = useRouter();
  useRedirectIfAuthenticated();
  const f = useForm<z.infer<typeof registerSchema>>({ resolver: zodResolver(registerSchema), defaultValues: { full_name: "", email: "", password: "" } });
  const [error, setError] = useState<string | null>(null);
  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={f.handleSubmit(async (v) => {
        setError(null);
        try {
          await register(v.email, v.password, v.full_name);
          toast.success("Account created. Check your email to verify your address.");
          router.replace("/dashboard");
        } catch (e) {
          setError(errorMessage(e));
        }
      })}
    >
      <div>
        <h1 className="text-lg font-semibold">Create your account</h1>
        <p className="text-sm text-muted-foreground">A personal workspace is created for you.</p>
      </div>
      <Field label="Full name" htmlFor="full_name">
        <Input id="full_name" autoComplete="name" {...f.register("full_name")} />
      </Field>
      <Field label="Email" htmlFor="email" error={f.formState.errors.email?.message}>
        <Input id="email" type="email" autoComplete="email" {...f.register("email")} aria-invalid={!!f.formState.errors.email} />
      </Field>
      <Field label="Password" htmlFor="password" error={f.formState.errors.password?.message} hint="10+ characters, three of: lowercase, uppercase, digits, symbols.">
        <Input id="password" type="password" autoComplete="new-password" {...f.register("password")} aria-invalid={!!f.formState.errors.password} />
      </Field>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <Button type="submit" className="w-full" disabled={f.formState.isSubmitting}>
        {f.formState.isSubmitting && <Loader2 className="size-4 animate-spin" />} Create account
      </Button>
      <p className="text-center text-sm text-muted-foreground">
        Already have an account? <Link href="/login" className="font-medium text-primary">Sign in</Link>
      </p>
    </form>
  );
}

export function ForgotForm() {
  const f = useForm<{ email: string }>({ resolver: zodResolver(z.object({ email: z.string().email("Enter a valid email") })), defaultValues: { email: "" } });
  const [sent, setSent] = useState<string | null>(null);
  if (sent) return (
    <div className="space-y-3">
      <h1 className="text-lg font-semibold">Check your email</h1>
      <p className="text-sm text-muted-foreground">{sent}</p>
      <p className="text-xs text-muted-foreground">In local development without SMTP, the reset link is printed in the API server log.</p>
      <Link href="/login" className="text-sm font-medium text-primary">Back to sign in</Link>
    </div>
  );
  return (
    <form noValidate className="space-y-4" onSubmit={f.handleSubmit(async (v) => {
      try {
        const r = await api<{ message: string }>("/auth/forgot-password", { json: v });
        setSent(r.message);
      } catch (e) {
        toast.error(errorMessage(e));
      }
    })}>
      <div>
        <h1 className="text-lg font-semibold">Reset your password</h1>
        <p className="text-sm text-muted-foreground">We&apos;ll email you a reset link valid for one hour.</p>
      </div>
      <Field label="Email" htmlFor="email" error={f.formState.errors.email?.message}>
        <Input id="email" type="email" autoComplete="email" {...f.register("email")} />
      </Field>
      <Button type="submit" className="w-full" disabled={f.formState.isSubmitting}>Send reset link</Button>
      <Link href="/login" className="block text-center text-sm text-muted-foreground">Back to sign in</Link>
    </form>
  );
}

export function ResetForm() {
  const sp = useSearchParams();
  const router = useRouter();
  const token = sp.get("token") ?? "";
  const f = useForm<{ password: string }>({ resolver: zodResolver(z.object({ password: passwordSchema })), defaultValues: { password: "" } });
  if (!token) return <p className="text-sm text-destructive">This reset link is missing its token. Request a new one.</p>;
  return (
    <form noValidate className="space-y-4" onSubmit={f.handleSubmit(async (v) => {
      try {
        await api("/auth/reset-password", { json: { token, new_password: v.password } });
        toast.success("Password updated. Please sign in.");
        router.replace("/login");
      } catch (e) {
        toast.error(errorMessage(e));
      }
    })}>
      <h1 className="text-lg font-semibold">Choose a new password</h1>
      <Field label="New password" htmlFor="password" error={f.formState.errors.password?.message}>
        <Input id="password" type="password" autoComplete="new-password" {...f.register("password")} />
      </Field>
      <Button type="submit" className="w-full" disabled={f.formState.isSubmitting}>Update password</Button>
    </form>
  );
}

export function VerifyEmail() {
  const sp = useSearchParams();
  const token = sp.get("token");
  const [result, setResult] = useState<{ state: "pending" | "ok" | "error"; msg: string }>({ state: "pending", msg: "" });
  const state = token ? result.state : "error";
  const msg = token ? result.msg : "Missing verification token.";
  const setState = (s: "ok" | "error") => setResult((r) => ({ ...r, state: s }));
  const setMsg = (m: string) => setResult((r) => ({ ...r, msg: m }));
  useEffect(() => {
    if (!token) return;
    api("/auth/verify-email", { json: { token } })
      .then(() => setState("ok"))
      .catch((e) => {
        setState("error");
        setMsg(errorMessage(e));
      });
  }, [token]);
  return (
    <div className="space-y-3 text-center">
      {state === "pending" && <p className="text-sm text-muted-foreground"><Loader2 className="mr-1 inline size-4 animate-spin" /> Verifying…</p>}
      {state === "ok" && <><h1 className="text-lg font-semibold">Email verified</h1><Link href="/dashboard" className="text-sm font-medium text-primary">Continue to DocuMind</Link></>}
      {state === "error" && <><h1 className="text-lg font-semibold">Verification failed</h1><p className="text-sm text-muted-foreground">{msg}</p></>}
    </div>
  );
}
