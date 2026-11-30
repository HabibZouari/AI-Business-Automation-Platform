import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusBadge } from "@/components/ui/badge";
import { api, ApiError, getAccessToken, setAccessToken } from "@/lib/api";
import { fmtDuration, fmtMinutes, fmtMoney, fmtNumber, titleCase } from "@/lib/utils";

describe("formatters", () => {
  it("never invents numbers for missing values", () => {
    expect(fmtNumber(null)).toBe("—");
    expect(fmtMinutes(undefined)).toBe("—");
    expect(fmtDuration(null)).toBe("—");
  });
  it("formats durations and money", () => {
    expect(fmtDuration(0.25)).toBe("250 ms");
    expect(fmtDuration(90)).toBe("1m 30s");
    expect(fmtMinutes(90)).toBe("1.5 h");
    expect(fmtMoney(1680, "EUR")).toMatch(/1,?680/);
    expect(titleCase("awaiting_approval")).toBe("Awaiting Approval");
  });
});

describe("StatusBadge", () => {
  it("always renders a text label (status is never color-only)", () => {
    render(<StatusBadge status="awaiting_approval" />);
    expect(screen.getByText("Awaiting Approval")).toBeTruthy();
  });
});

describe("api client", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    setAccessToken(null);
  });

  it("refreshes the session once on 401 and retries", async () => {
    setAccessToken("expired");
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        calls.push(`${init.method} ${url} ${(init.headers as Record<string, string>)?.Authorization ?? ""}`);
        if (url.endsWith("/auth/refresh")) return new Response(JSON.stringify({ access_token: "fresh" }), { status: 200, headers: { "content-type": "application/json" } });
        const auth = (init.headers as Record<string, string>).Authorization;
        if (auth === "Bearer expired") return new Response("{}", { status: 401 });
        return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json" } });
      }),
    );
    const result = await api<{ ok: boolean }>("/agents");
    expect(result.ok).toBe(true);
    expect(getAccessToken()).toBe("fresh");
    expect(calls).toHaveLength(3);
  });

  it("surfaces API error details", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Requires role 'manager' or higher" }), { status: 403, headers: { "content-type": "application/json" } })));
    await expect(api("/agents", { method: "POST", body: {} })).rejects.toMatchObject({ status: 403, message: "Requires role 'manager' or higher" });
    await expect(api("/x")).rejects.toBeInstanceOf(ApiError);
  });
});
