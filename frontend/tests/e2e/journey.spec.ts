import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const SHOTS = path.resolve(__dirname, "../../../docs/screenshots");
const email = `e2e-${Date.now()}@example.com`;
const password = "E2e-Test-Passw0rd!";

async function shot(page: Page, name: string) {
  await page.waitForTimeout(400); // let charts/animations settle
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: false });
}

test.describe.configure({ mode: "serial" });

test("protected routes redirect to login and bad credentials are rejected", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login\?next=%2Fdashboard/);
  await page.getByLabel("Email").fill("nobody@example.com");
  await page.getByLabel("Password").fill("Wrong-Passw0rd!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Invalid email or password")).toBeVisible();
});

test("full user journey", async ({ page }) => {
  // 1-3. landing → register → dashboard (personal workspace)
  await page.goto("/");
  await shot(page, "01-landing");
  await page.getByRole("link", { name: "Get started" }).click();
  await page.getByLabel("Full name").fill("Alex Rivera");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/dashboard/);

  // 4-6. load demo knowledge base → documents processed by the real worker
  await page.getByRole("button", { name: "Load demo data" }).click();
  await expect(page.getByText(/Demo documents are being processed/)).toBeVisible();
  await page.getByRole("link", { name: "Documents" }).first().click();
  await expect(page.getByText("completed", { exact: true })).toHaveCount(11, { timeout: 180_000 });
  await shot(page, "03-document-library");
  await page.goto("/dashboard");
  await expect(page.getByText("Recent documents")).toBeVisible();
  await shot(page, "02-dashboard");

  await page.goto("/knowledge-bases");
  await page.getByRole("link", { name: /Northwind Robotics \(demo, fictional\)/ }).click();
  await expect(page.getByText("Configuration")).toBeVisible();
  await shot(page, "04-knowledge-base");

  // 7-11. ask → streamed, cited answer → open citation → highlighted source page
  await page.goto("/chat");
  await page.getByLabel("Your question").fill("Which supplier provided most of the lidar units, and what share did it have?");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]+/);
  await expect(page.getByText(/evidence$/).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/Lumora/).first()).toBeVisible();
  await shot(page, "05-chat-cited-answer");
  await page.getByRole("button", { name: "Open source 1" }).first().click();
  await expect(page.getByRole("link", { name: /Open in document viewer/ })).toBeVisible();
  await shot(page, "06-citation-panel");
  await page.getByRole("link", { name: /Open in document viewer/ }).click();
  await expect(page.getByAltText(/^Page \d+/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/Cited passage highlighted/)).toBeVisible();
  await shot(page, "07-document-viewer-highlight");

  // Retrieval inspector for the answer
  await page.goBack();
  await page.getByRole("link", { name: "Inspect", exact: true }).first().click();
  await expect(page.getByText("Hybrid fusion")).toBeVisible();
  await page.getByRole("button", { name: /Reranking/ }).click();
  await shot(page, "08-retrieval-inspector");

  // Search
  await page.goto("/search");
  await page.getByLabel("Search query").fill("API rate limit per key");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByText(/results from \d+ candidates/)).toBeVisible();
  await shot(page, "09-search");

  // Document comparison (contract v1 vs v2)
  await page.goto("/compare");
  await page.getByRole("button", { name: /Documents: all/ }).click();
  await page.getByLabel("Filter Documents").fill("Master Services");
  const boxes = page.getByRole("checkbox");
  await boxes.nth(0).click();
  await boxes.nth(1).click();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /Compare 2 documents/ }).click();
  await expect(page.getByRole("tab", { name: "Side by side" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/changed from/).first()).toBeVisible();
  await shot(page, "10-comparison-summary");
  await page.getByRole("tab", { name: "Side by side" }).click();
  await shot(page, "11-comparison-side-by-side");

  // 12-13. evaluation run + experiment comparing configurations
  await page.goto("/evaluation");
  await page.getByRole("link", { name: "Northwind demo questions" }).click();
  await page.getByRole("button", { name: "Run evaluation" }).click();
  await page.getByRole("button", { name: "Start" }).click();
  await expect(page).toHaveURL(/\/evaluation\/runs\//);
  await expect(page.getByText("completed", { exact: true }).first()).toBeVisible({ timeout: 180_000 });
  await expect(page.getByText("Hit@5").first()).toBeVisible();
  await shot(page, "12-evaluation-run");

  await page.goto("/experiments");
  await page.getByRole("button", { name: "New experiment" }).click();
  await page.getByLabel("Name").fill("Hybrid vs dense vs keyword");
  await page.getByLabel("Dataset").click();
  await page.getByRole("option", { name: /Northwind demo questions/ }).click();
  await page.getByRole("button", { name: /Configurations: all/ }).click();
  for (const name of ["Demo: hybrid + rerank + MMR", "Demo: dense only, no rerank", "Demo: keyword only"]) {
    await page.getByRole("checkbox").nth(["Demo: hybrid + rerank + MMR", "Demo: dense only, no rerank", "Demo: keyword only"].indexOf(name)).click();
  }
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Run experiment" }).click();
  await expect(page).toHaveURL(/\/experiments\/[0-9a-f-]+/);
  await expect(page.getByText("Metrics by configuration")).toBeVisible({ timeout: 240_000 });
  await shot(page, "13-experiment-leaderboard");

  // 14-15. report generation + export
  await page.goto("/reports");
  await page.getByRole("button", { name: "New report" }).first().click();
  await page.getByLabel("Title").fill("Northwind risk review");
  await page.getByLabel("Topic / brief").fill("Operational and supply-chain risks for Northwind Robotics and mitigations");
  await page.getByRole("button", { name: "Generate report" }).click();
  await expect(page).toHaveURL(/\/reports\/[0-9a-f-]+/);
  await expect(page.getByRole("button", { name: "Export" })).toBeEnabled({ timeout: 180_000 });
  await shot(page, "14-report");
  await page.getByRole("button", { name: "Export" }).click();
  const download = page.waitForEvent("download");
  await page.getByRole("menuitem", { name: "PDF (.pdf)" }).click();
  expect((await download).suggestedFilename()).toMatch(/\.pdf$/);

  // analytics, intelligence, settings
  await page.goto("/analytics");
  await expect(page.getByText("Documents uploaded over time")).toBeVisible();
  await shot(page, "15-analytics");
  await page.goto("/intelligence?tab=timeline");
  await page.getByRole("button", { name: "Build timeline" }).click();
  await expect(page.locator("ol li").first()).toBeVisible({ timeout: 60_000 });
  await shot(page, "16-timeline");
  await page.goto("/settings?tab=ai");
  await expect(page.getByText("Model providers")).toBeVisible();
  await shot(page, "17-settings-ai");

  // 16-17. delete a document → gone from the library
  await page.goto("/documents");
  await page.getByLabel("Search documents").fill("battery-health");
  await expect(page.getByRole("link", { name: "battery-health-snapshot" })).toBeVisible();
  await page.getByRole("button", { name: /Actions for battery-health-snapshot/ }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await page.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("No documents match these filters")).toBeVisible();

  // mobile layout
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/dashboard");
  await expect(page.getByRole("button", { name: "Open navigation" })).toBeVisible();
  await shot(page, "18-mobile-dashboard");
});
