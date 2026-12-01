import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { passwordSchema } from "@/components/auth-forms";
import { EvidenceBadge, StatusBadge } from "@/components/common";
import { TooltipProvider } from "@/components/ui/tooltip";
import { bytes, ms, pct } from "@/lib/format";

vi.mock("@/lib/auth", () => ({ useAuth: () => ({ status: "anonymous", login: vi.fn(), register: vi.fn() }) }));

describe("password policy (mirrors the backend)", () => {
  it("accepts strong and rejects weak passwords", () => {
    expect(passwordSchema.safeParse("Str0ng-Passw0rd!").success).toBe(true);
    expect(passwordSchema.safeParse("short").success).toBe(false);
    expect(passwordSchema.safeParse("alllowercaseletters").success).toBe(false);
  });
});

describe("RegisterForm", () => {
  it("shows validation errors without calling the API", async () => {
    const { RegisterForm } = await import("@/components/auth-forms");
    render(<RegisterForm />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "not-an-email" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "weak" } });
    fireEvent.click(screen.getByRole("button", { name: /create account/i }));
    await waitFor(() => expect(screen.getByText("Enter a valid email")).toBeInTheDocument());
    expect(screen.getByText("At least 10 characters")).toBeInTheDocument();
  });
});

describe("badges and formatters", () => {
  it("renders status and evidence badges", () => {
    render(<TooltipProvider><StatusBadge status="embedding" progress={0.5} /><EvidenceBadge level="weak" /></TooltipProvider>);
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText("Weak evidence")).toBeInTheDocument();
  });

  it("formats sizes, durations and percentages", () => {
    expect(bytes(1536)).toBe("1.5 KB");
    expect(ms(1500)).toBe("1.5 s");
    expect(ms(12)).toBe("12 ms");
    expect(pct(0.834, 1)).toBe("83.4%");
  });
});
