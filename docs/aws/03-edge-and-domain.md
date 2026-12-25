# 03 · Edge and domain

## What CloudFront does
One distribution, your domain, two behaviors:
- default path → S3 frontend bucket (private, reached through Origin Access Control). A small CloudFront Function rewrites unknown paths to `index.html` for single-page apps and adds security headers.
- `/api/*` → the host (stage 0) or the load balancer through a VPC origin (stage 2). Caching is off for the API unless you opt specific paths in; all headers needed for auth (`Authorization`) are forwarded.
- CloudFront appends the viewer's address to `X-Forwarded-For`, after anything the viewer sent itself. The API trusts only the entry its own proxies added: `TSP_TRUSTED_PROXY_HOPS` from the right (1 for CloudFront straight to the host, 2 with the stage 2 load balancer; the stack sets it). Rate limits, the audit log and the staff console's IP allowlist all use that address.
- CloudFront forwards large request bodies, so the API caps them itself: `TSP_MAX_BODY_BYTES` (default 1 MiB, 0 for no cap). A bigger declared `Content-Length` gets 413 `payload_too_large` before the route runs, and a chunked body is stopped with 413 once it passes the cap. File uploads go straight to S3 and are not affected.

CloudFront is also your edge layer. There are no separate edge compute nodes. Add CloudFront Functions or Lambda@Edge only if you measure a need (A/B routing, per-country logic).

CloudFront pricing has a free plan and paid flat-rate plans in addition to pay-as-you-go. Check the current options and their request/transfer limits when you deploy, and pick the cheapest that covers your traffic. Plan choice is a config value.

## Firewall rules (AWS WAF)
The stack creates no web ACL. A flat-rate CloudFront plan requires one on the distribution and lets you edit its rules in the console. After you subscribe, copy the web ACL's ARN into `cloudfront_web_acl_arn` in your environment config and deploy. Without that line the next deploy tries to remove the web ACL.

On a paid plan, turn these on (the Free plan has room for them too, since each counts as one of its rules):

| Rule | What to change |
|---|---|
| `AWSManagedRulesAmazonIpReputationList` | nothing |
| `AWSManagedRulesCommonRuleSet` (core rule set) | set `SizeRestrictions_BODY` and `CrossSiteScripting_BODY` to **Count** |
| `AWSManagedRulesKnownBadInputsRuleSet` | nothing |
| Rate-based rule, per IP, for paths that start with `/api/` | block above about 2,000 requests in 5 minutes, then tune from your logs |

Why the two overrides: the core rule set blocks any request body over 8 KB, and bodies that look like markup. This API accepts up to 1 MiB (`TSP_MAX_BODY_BYTES`), so long stories, AI prompts and large payment webhooks would be refused. The API validates and caps bodies itself.

Set every rule to **Count** for a few days first, read what it would have blocked, then switch to Block. Keep the per-IP limit generous: many mobile users can share one address.

## Certificates
CloudFront requires its certificate in **us-east-1**. `tsp.infra` creates an ACM certificate there for your domain (`app.example.com`, optionally `api` and `auth` names) using DNS validation.

## DNS at an external registrar
Your DNS is not in Route 53, so CDK cannot create records for you. The deploy prints the records; add them at your registrar:

1. **Certificate validation:** for each domain, a `CNAME` named `_abc123.app.example.com` pointing to the value ACM gives you. Add it before the first deploy finishes, or the stack waits (and times out) at certificate validation.
2. **Site:** `app.example.com` → `CNAME` to `dxxxxxxxxxxxx.cloudfront.net`.
3. **Apex domain** (`example.com`): plain DNS does not allow a CNAME at the apex. Use your provider's flattening: **Cloudflare** (CNAME flattening, set proxy to *DNS only*), **Namecheap/others** (ALIAS/ANAME record). If yours has neither, use `www.` and redirect the apex.
4. **Cognito custom domain** (`auth.example.com`): a `CNAME` to the CloudFront domain Cognito prints. Cognito needs the parent domain to resolve before it accepts the custom domain.

If you would rather automate this, delegate a sub-domain to Route 53 ($0.50/month per hosted zone) and set `domain.route53_zone` in config; CDK then manages every record. Nothing else changes.

## Frontend deploys
CI runs `aws s3 sync` of your build output followed by a CloudFront invalidation of `/*`. Files with a content hash in their name (`_astro/`, `assets/`, `app/assets/`, `_expo/static/`) are cached for a year; pages, `config.json`, the sitemap and the rest are sent with `no-cache`, so a deploy shows at once. If your build puts hashed files somewhere else, add that folder to the workflow.
