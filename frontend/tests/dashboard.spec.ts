import { test, expect } from "@playwright/test";

test("access requires a valid token", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Dashboard access token").fill("wrong");
  await page.getByRole("button", { name: "Connect workspace" }).click();
  await expect(page.getByRole("alert")).toContainText(
    "Invalid dashboard token",
  );
  await expect(page.getByLabel("Dashboard access token")).toBeVisible();
});

test("queued manual review completes and persists in history", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page.getByLabel("Dashboard access token").fill("browser-test-token");
  await page.getByRole("button", { name: "Connect workspace" }).click();
  await page
    .getByRole("button", { name: "New review", exact: true })
    .first()
    .click();
  await page.getByLabel("Review name").fill("Browser demo review");
  await page.getByRole("button", { name: "Load example" }).click();
  await page.getByRole("button", { name: "Run review" }).click();
  await expect(
    page.getByRole("heading", { name: "Deletion authorization bypass" }),
  ).toBeVisible({ timeout: 30000 });
  await expect(
    page.getByText("Demo rule output · not an AI review"),
  ).toBeVisible();
  await page.getByText("Supporting evidence").click();
  await expect(
    page.getByText("can_delete returns True unconditionally", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "All reviews" }).click();
  await page.getByRole("button", { name: "Refresh", exact: false }).click();
  await page.getByLabel("Search reviews").fill("Browser demo");
  await expect(
    page.getByRole("button", {
      name: "Browser demo review Manual diff review",
      exact: true,
    }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Benchmarks" }).click();
  await expect(
    page.getByText("A workflow check, not a general accuracy claim."),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("mobile dashboard stays within viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByLabel("Dashboard access token").fill("browser-test-token");
  await page.getByRole("button", { name: "Connect workspace" }).click();
  await expect(
    page.getByRole("heading", { name: "Review overview." }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});

test("an unconfirmed GitHub post has a receipt-only recheck", async ({ page }) => {
  const record = {
    id: "github-42", title: "example/reporting #15", source: "github", status: "failed", approach: "plain",
    created_at: "2026-12-10T00:00:00Z", duration_ms: 200, findings: [], finding_count: 0,
    metadata: { publication: "unconfirmed" }, error: "GitHub posting could not be confirmed.",
  };
  let checks = 0;
  await page.route("**/api/dashboard/runs", async route => route.fulfill({ json: [record] }));
  await page.route("**/api/dashboard/runs/github-42", async route => route.fulfill({ json: record }));
  await page.route("**/api/dashboard/runs/github-42/retry", async route => {
    expect(route.request().method()).toBe("POST");
    checks += 1;
    await route.fulfill({ status: 202, json: { ...record, status: "completed", error: null,
                                              metadata: { publication: "confirmed", github_review_id: 91 } } });
  });
  await page.goto("/");
  await page.getByLabel("Dashboard access token").fill("browser-test-token");
  await page.getByRole("button", { name: "Connect workspace" }).click();
  await page.getByRole("button", { name: "Open example/reporting #15", exact: true }).click();
  await expect(page.getByText("GitHub posting unconfirmed · no automatic repost")).toBeVisible();
  await page.getByRole("button", { name: "Recheck GitHub" }).click();
  await expect(page.getByText("GitHub posting confirmed")).toBeVisible();
  expect(checks).toBe(1);
});

test("evidence lab compares reruns and exports only the orphan patch", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByLabel("Dashboard access token").fill("browser-test-token");
  await page.getByRole("button", { name: "Connect workspace" }).click();
  await page.getByRole("button", { name: "Evidence lab" }).click();
  await page.getByRole("button", { name: "Analyze sample" }).click();
  await expect(page.getByRole("heading", { name: "Environment changed" })).toBeVisible();
  await expect(page.getByRole("row", { name: /Runner image/ })).toContainText("Changed");
  await page.getByLabel("Scenario").selectOption("missing");
  await page.getByRole("button", { name: "Analyze sample" }).click();
  await expect(page.getByRole("heading", { name: "Not enough evidence" })).toBeVisible();
  await page.getByRole("button", { name: "Cleanup", exact: true }).click();
  await page.getByText("checkout._legacy_fee", { exact: true }).click();
  await page.getByText("Preview proposed patch").click();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download patch" }).click();
  expect((await download).suggestedFilename()).toBe("review-agent-cleanup.patch");
  await page.getByText("checkout._apply_discount", { exact: true }).click();
  await expect(page.getByText(/A local literal registry still binds this callback/)).toBeVisible();
  expect(await page.getByRole("button", { name: "Download patch" }).count()).toBe(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test("GitHub PR detail binds CI imports and shows cleanup beside review", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Dashboard access token").fill("browser-test-token");
  await page.getByRole("button", { name: "Connect workspace" }).click();
  await page.getByRole("button", { name: "Open demo/checkout #22", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Changed code" })).toBeVisible();
  const environment = { runner: "image-one", runtime: "python", dependencies: "lock",
    workflow: "ci-v1", executor: "pytest" };
  const data = { schema: 1, test: "test_checkout::test_fee", repository: "demo/checkout", pr_number: 22,
    head: "b".repeat(40), base: "a".repeat(40), attempts: [
      { id: "a", commit: "b".repeat(40), outcome: "fail", environment },
      { id: "b", commit: "b".repeat(40), outcome: "pass", environment: {...environment, runner: "image-two"} },
    ] };
  const upload = async (value: object) => {
    await page.getByLabel("CI evidence JSON").setInputFiles({
      name: "evidence.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(value)),
    });
    await page.getByRole("button", { name: "Compare runs" }).click();
  };
  await upload({...data, pr_number: 23});
  await expect(page.getByRole("alert")).toContainText("does not match");
  await upload(data);
  await expect(page.getByRole("heading", { name: "Environment changed" })).toBeVisible();
  await page.getByRole("button", { name: "Load GitHub runs" }).click();
  await expect(page.getByRole("link", { name: "Open run on GitHub" })).toHaveAttribute("href",
    "https://github.com/demo/checkout/actions/runs/98");
  await page.getByRole("button", { name: "View attempts: Checkout CI" }).click();
  await expect(page.getByRole("link", { name: "Attempt 1" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Attempt 2" })).toBeVisible();
  await page.getByRole("button", { name: "Analyze evidence artifact: Checkout CI" }).click();
  await expect(page.getByRole("link", { name: "GitHub Actions run 98" })).toBeVisible();
  await page.getByRole("button", { name: "Cleanup", exact: true }).click();
  await page.getByRole("button", { name: "Inspect pinned Python sources" }).click();
  await expect(page.getByText("checkout._legacy_fee", { exact: true })).toBeVisible();
  await expect(page.getByText("checkout._apply_discount", { exact: true })).toBeVisible();
});
