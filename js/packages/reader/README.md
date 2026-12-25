# @tsp/reader

React components for the reader side of a product built on the kit: a story list with search, related stories, an article page, the before/after position poll and readers' takes. They render from the shapes in the generated API client (`@tsp/api-client`), so a product passes API answers straight in. Text from content and readers is always rendered as text, never as HTML.

A product installs it from a kit release, together with `@tsp/api-client`: see [js/README.md](../../README.md#using-api-client-and-reader-in-a-product).

| Export | What it does |
|---|---|
| `StoryList` | An archive page over the published stories: search, topic and month filters, newest first, paged. `href` gives each story's address; `initial` and `onFilters` tie the filters to the page's address. |
| `RelatedStories`, `StoryCards` | Stories sharing a topic with the one shown (nothing when there are none), and the plain list both use. |
| `ArticlePage` | Title, summary, byline, published and updated dates, disclosure blocks, the body, the public corrections log. `before` renders above the body (the 'before' poll), `children` below it (the 'after' poll, takes). `preview` marks a paywalled preview and shows a prompt where the body stops. `onProgress` reports reading progress for the reading receipt. |
| `Blocks` | The body alone. Built in: `paragraph`, `heading` (`level` 2 to 4), `quote` (`text`, `cite`), `list` (`items`, `ordered`), `image` (`src`, `alt`, `caption`; only web or site-relative addresses; an image with `ai_image` also shows its `ai_label` in a caption of class `tsp-reader-ai-label`). `renderBlock` draws a product's own types first; unknown types render nothing. |
| `PollCard`, `PollList`, `usePolls`, `PollResults` | A one- or two-axis position poll. A reader answers once before reading and once after; answers are final. The 'after' card shows the reader's own shift and how everyone answered, which the API withholds until `min_k` people have answered. `usePolls` loads an item's polls once so the 'before' and 'after' cards stay in step. |
| `Takes` | Accepted takes by side, newest first, paged, and a form to add one. The form explains each reason a reader cannot submit yet (`not_signed_in`, `not_subscribed`, `onboarding_incomplete`, `not_read`), and a new take is shown as pending review. Takes have no replies by design. |
| `ReaderApi` | The engage and public CMS routes through the generated client for one publishing organization: `stories`, `story`, `related`, `topics`, `months`, `polls`, `answer`, `aggregate`, `ping`, `takes`, `eligibility`, `submitTake`, `corrections`. It implements the `StoryActions`, `PollActions` and `TakeActions` the components take, so tests and previews can pass fakes. Make it once (outside render, or with `useMemo`): the components reload when it changes. |
| `readingReporter`, `useReadingProgress`, `ReadingTracker` | Send pings for the reading receipt (visible seconds, furthest scroll, whether the end was reached) every 15 seconds, at the end and when the page is hidden. Failed pings are dropped. |

Every visible string is in a `labels` object (`STORY_LABELS`, `ARTICLE_LABELS`, `POLL_LABELS`, `TAKES_LABELS`) that a product overrides per component, for its own wording or language. Plain default styles are in `@tsp/reader/styles.css`; every class starts with `tsp-reader-`.

```tsx
import { createApiClient } from "@tsp/api-client";
import { ArticlePage, PollList, ReaderApi, Takes, readingReporter, usePolls } from "@tsp/reader";
import "@tsp/reader/styles.css";

const api = new ReaderApi(createApiClient({ token: () => session.accessToken }), PUBLISHER_ORG_ID);

function Story({ itemId, article, corrections }) {
  const polls = usePolls(api, itemId);
  const [read, setRead] = useState(false);
  return (
    <ArticlePage
      article={article}
      corrections={corrections}
      before={<PollList state={polls} phase="before" actions={api} />}
      onProgress={readingReporter(api, itemId, (r) => r.read && setRead(true))}
    >
      <PollList state={polls} phase="after" actions={api} />
      <Takes itemId={itemId} actions={api} sides={[{ value: "for", label: "Agree" }, { value: "against", label: "Disagree" }]} eligibilityKey={read} />
    </ArticlePage>
  );
}
```

An archive page and the related stories under an article, on the public routes (served when the API sets `CMS_PUBLIC_ORG`):

```tsx
<StoryList actions={api} href={(s) => `/stories/${s.slug}`} />
<RelatedStories slug={slug} actions={api} href={(s) => `/stories/${s.slug}`} />
```

What the product does itself:
- **Serving the article.** `api.story(slug)` returns the published story, or its first blocks with `preview` set when the paywall is on and the reader has no access; pass it to `ArticlePage` with `publishedAt: story.published_at`. When the API has the paywall it starts the read receipt for a signed-in reader as it serves the full text. Without it, a product that wants receipts serves the story from its own server and calls `Receipts.start` there (pings answer 404 otherwise).
- **Sign-in.** Polls, pings, eligibility and submitting need a signed-in reader; reading takes and the corrections log do not. Pass `signedIn={false}` to `Takes` (and leave out the polls) for a signed-out reader.
- **The corrections log** is served only when the API sets `CMS_PUBLIC_ORG`.

```bash
cd js && npm ci
npm run typecheck -w @tsp/reader && npm test -w @tsp/reader
```
