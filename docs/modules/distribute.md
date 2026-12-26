# Distribution (`tsp.distribute`)

Newsletters, share cards, structured data, sitemaps and labelled AI illustrations for published content. Package: `python/packages/distribute`. Languages come from [`tsp.i18n`](i18n.md).

Your CMS adapts its rows to `Item(id, slug, published_at, variants={"en": Variant(title, summary), "hi": ...}, authors, free, ...)`. Nothing here depends on a particular CMS.

## Newsletter
`send_digest(session, notifier, catalog, items, recipients, segment=, languages=)` queues one marketing email per reader, in the reader's language (a language you do not publish in gets the default). Segments: `all`, `subscribers`, `free`. Build the notifier with `Templates(templates_dir())` so it finds the `digest` template.

Consent is not decided here: the notifier sends marketing mail only to people who opted in and are not suppressed, adds the unsubscribe link and the one-click header, and records `suppressed` for the rest. **Open and click tracking are not built**: there is no tracking pixel, and links go straight to your site.

## Share cards
`render_card(item, lang, site_name=)` returns a 1200×630 PNG. Fonts are bundled (Noto Sans and Noto Sans Devanagari, SIL Open Font License, text in `fonts/OFL.txt`). Devanagari needs text shaping from libraqm, which Pillow wheels include; without it the renderer refuses rather than draw broken letters. `get_or_render(store, item, lang)` caches the PNG in object storage under a key that changes when the title, summary or authors change. `social_meta` returns the `og:*` and `twitter:*` tags (`meta_html` escapes them for the page head).

## Search engines
- `jsonld_article(item, lang, base_url, publisher=)`: `NewsArticle` with language, dates, authors and, for gated items, `isAccessibleForFree: false` and `hasPart.cssSelector` (the same markup `tsp.paywall` describes).
- `sitemap(items, base_url, languages, lang=, default_lang=, page=, page_size=)`: one sitemap per language, every entry pointing at its translations with `xhtml:link` (the `hreflang` written the way search engines read it: `pt_br` becomes `pt-BR`; the address is unchanged). With `default_lang` each entry also names the default version as `x-default`, for readers whose language the site lacks. A language with more than `page_size` URLs (`SITEMAP_URLS`, 50,000, the most one file may list) is split: `sitemap_pages(items, languages, page_size=)` says how many files each language needs, `sitemap_name(lang, page)` names them (`sitemap-hi.xml`, then `sitemap-hi-2.xml`), and `sitemap_index(..., pages=)` lists them all. Lower `page_size` if your URLs carry many alternates, because a file may also not pass 50 MB. `news_sitemap` lists items from the last two days. `sitemap_index` and `robots_txt` (with an option to ask AI training crawlers to stay out; robots.txt is a request, not enforcement).
- Routes: `build_router(items, ...)` serves `/robots.txt`, `/sitemap.xml`, `/sitemap-<lang>.xml` (and `/sitemap-<lang>-<page>.xml` past the first page; `build_router(default_lang=, sitemap_page_size=)`), `/sitemap-news.xml`, plus social copy and card keys (the card route answers only for the site's languages).

## Social posting
Posting stays manual. `social_copy(item, lang, url, catalog)` returns ready-to-paste text for X (within 280 characters counting the link as 23), LinkedIn, Facebook and WhatsApp.

## AI illustrations
`generate_image(generator, store, prompt, style=, size=)` stores the image and a provenance record `images/<id>.json`: model, provider, a hash of the prompt (the prompt itself is not kept), style, size, time, and the provider's content credentials (C2PA) when it sends them. `OpenAIImageGenerator` speaks the common `/images/generations` shape. `BedrockImageGenerator(client, model="amazon.nova-canvas-v1:0")` uses Amazon Bedrock's image models that take a `TEXT_IMAGE` request (Nova Canvas, Titan Image Generator v2): pass a `bedrock-runtime` client from boto3 (the package adds no dependency) and the call runs in a thread. Sizes must be multiples of 16 from 320 to 4096 pixels a side, and the prompt with its style must fit `max_prompt_chars` (1024 for Nova Canvas; pass 512 for Titan); both are checked before anything is sent, and a refusal from the model's filters is a `ValueError` with its reason. Nova Canvas embeds content credentials in the image itself. Any object with `async generate(prompt, style, size)` works.

**Disclosure is enforced:** `ai_figure(...)` is the markup that passes (image inside a `<figure>` with a translated "AI-generated illustration" caption), and `ai_image_labelled(html, required_ids)` checks HTML you publish elsewhere. In the CMS, store a generated image as an `image` block with `ai_image` set to its id and `ai_label` set to the translated label (`catalog.t("ai_image.label", lang)`); the CMS's `ai_images_labelled` check blocks publishing when the label is missing. The image generator lives here, not in `tsp.ai`, to keep that package unchanged; move it there if you prefer.

## Not built
Open and click tracking, editing of generated images, image generation providers beyond the OpenAI shape and Amazon Bedrock, and posting to social networks.

## In the sample worker

`python/apps/worker` writes `robots.txt` and the sitemaps, renders share cards and sends the weekly newsletter from the organization's published CMS items; see its [README](../../python/apps/worker/README.md).
