# @tsp/reader-site

A small reader site on top of [`@tsp/reader`](../reader/README.md): the story archive (search, topic and month filters kept in the address), an article page with its corrections log and related stories, and a prompt where a paywalled preview stops. Copy it as the start of a product's public site.

```
cd js && npm ci
VITE_PUBLISHER_ORG_ID=<organization id> npm run dev -w @tsp/reader-site   # proxies /api to http://localhost:8000
npm test -w @tsp/reader-site
```

`VITE_PUBLISHER_ORG_ID` is the publishing organization; `VITE_SITE_TITLE` names the site. The API must serve the public story routes (`CMS_PUBLIC_ORG`, see [cms](../../../docs/modules/cms.md)). Not here yet: reader sign-in, the before/after polls and takes (the `@tsp/reader` components exist; they need a signed-in client).
