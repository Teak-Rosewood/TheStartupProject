import { expect, test, type Page } from "@playwright/test";
import { apiSession, newEmail, newsroom, signIn } from "./support";

const badge = (page: Page) => page.locator(".state").first();

test("a writer drafts a story, and a second editor approves and publishes it", async ({ browser }) => {
  const writer = newEmail("writer");
  const reviewer = newEmail("reviewer");
  const { orgId, name } = await newsroom(writer, reviewer);
  const title = "Monsoon arrives early";

  // Writer: new story, write, save, send for review.
  const w = await (await browser.newContext()).newPage();
  await signIn(w, writer);
  await w.getByRole("link", { name }).click();
  await w.getByRole("link", { name: "Stories" }).click();
  await expect(w.getByText("No stories here yet.")).toBeVisible();
  await w.getByRole("link", { name: "New story" }).click();
  await w.getByLabel("Title").fill(title);
  await expect(w.getByLabel("Address (slug)")).toHaveValue("monsoon-arrives-early");
  await w.getByRole("button", { name: "Create and start writing" }).click();

  await expect(w.getByRole("heading", { name: title })).toBeVisible();
  await expect(badge(w)).toHaveText("Draft");
  await expect(w.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
  await w.getByLabel("Summary").fill("Rain reached the coast a week ahead of the forecast.");
  await w.getByRole("textbox", { name: /^Story\b/ }).fill("The first showers came on Monday.\n\n## What comes next\n\nFarmers are sowing early.");
  await expect(w.getByText("unsaved changes")).toBeVisible();
  await w.getByRole("button", { name: "Save", exact: true }).click();
  await expect(w.getByRole("status")).toHaveText("Saved as version 1.");
  await expect(w.getByText("1 saved version")).toBeVisible();

  await w.getByRole("button", { name: "Submit for review" }).click();
  await expect(w.getByRole("status")).toHaveText("Sent for review.");
  await expect(badge(w)).toHaveText("In review");

  // The writer is an owner and sees the review buttons, but the API keeps two pairs of eyes.
  await w.getByRole("link", { name: "Review view" }).click();
  await w.getByRole("button", { name: "Approve" }).click();
  await expect(w.getByRole("alert")).toContainText("cannot be approved by the person who wrote it");
  await expect(badge(w)).toHaveText("In review");

  // Reviewer: find it in the queue, read it, approve, publish.
  const r = await (await browser.newContext()).newPage();
  await signIn(r, reviewer, `/app/orgs/${orgId}/review`);
  await expect(r.getByRole("heading", { name: "Review queue" })).toBeVisible();
  await r.getByRole("link", { name: title }).click();
  await expect(r.getByRole("heading", { name: title, level: 1 })).toBeVisible();
  await expect(r.getByRole("heading", { name: "What comes next" })).toBeVisible();
  await expect(r.getByText("Farmers are sowing early.")).toBeVisible();
  await r.getByRole("button", { name: "Approve" }).click();
  await expect(badge(r)).toHaveText("Approved");
  await r.getByRole("button", { name: "Publish now" }).click();
  await expect(badge(r)).toHaveText("Published");
  await expect(r.getByRole("listitem").filter({ hasText: "current" })).toContainText("published");

  // The queue is empty again, and the published filter lists the story.
  await r.getByRole("link", { name: "Review queue" }).click();
  await expect(r.getByText("Nothing is waiting for review.")).toBeVisible();
  await r.goto(`/app/orgs/${orgId}/stories`);
  await r.getByRole("group", { name: "Filter by state" }).getByRole("button", { name: "Published", exact: true }).click();
  await expect(r).toHaveURL(/state=published/);
  await expect(r.getByRole("link", { name: title })).toBeVisible();
});

test("asking for changes sends the story back to its writer as a draft", async ({ browser }) => {
  const writer = newEmail("writer");
  const reviewer = newEmail("reviewer");
  const { orgId } = await newsroom(writer, reviewer);
  // The draft itself is set up through the API; the first test covers writing it in the browser.
  const w = await apiSession(writer);
  const item = await w.call<{ id: string; lang: string }>("POST", "/cms/items", { type: "article", slug: "late-trains" }, { orgId });
  await w.call("POST", `/cms/items/${item.id}/versions`, {
    lang: item.lang, title: "Late trains", summary: "", body: [{ type: "paragraph", text: "Trains ran late." }],
    author_kind: "human", disclosures: [], change_note: "",
  }, { orgId });
  await w.call("POST", `/cms/items/${item.id}/submit`, undefined, { orgId });

  const r = await (await browser.newContext()).newPage();
  await signIn(r, reviewer, `/app/orgs/${orgId}/stories/${item.id}/review`);
  await expect(badge(r)).toHaveText("In review");
  await r.getByLabel("What needs changing").fill("Say which line and by how long.");
  await r.getByRole("button", { name: "Request changes" }).click();
  await expect(badge(r)).toHaveText("Draft");
  await expect(r.getByRole("button", { name: "Approve" })).toHaveCount(0);

  // The writer finds it back in draft, with the earlier text loaded into the editor.
  const page = await (await browser.newContext()).newPage();
  await signIn(page, writer, `/app/orgs/${orgId}/stories`);
  // A label that wraps a text box counts the text in it as part of its name, so these match on how it starts.
  await page.getByRole("link", { name: "Late trains" }).click();
  await expect(page.getByRole("textbox", { name: /^Story\b/ })).toHaveValue("Trains ran late.");
  await page.getByRole("textbox", { name: /^Story\b/ }).fill("Trains on the harbour line ran 40 minutes late.");
  await page.getByLabel("Change note (for editors)").fill("Named the line and the delay");
  await page.getByRole("button", { name: "Submit for review" }).click();
  await expect(page.getByRole("status")).toHaveText("Sent for review.");
  await expect(page.getByText("2 saved versions")).toBeVisible();
  await expect(badge(page)).toHaveText("In review");
});
