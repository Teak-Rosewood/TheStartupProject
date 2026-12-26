# API reference

TheStartupProject sample API 0.3.0: 200 routes, 244 schemas.

Every route the sample API (`python/apps/api`) can serve, with every optional router switched on.
Generated from [`openapi.json`](../../js/packages/api-client/openapi.json) by
`python -m tsp_api.reference`; do not edit by hand. Run `make api-client` after changing a route.

- **Base path**: every route starts with `TSP_API_PREFIX` (`/api` by default).
- **Signing in**: routes for a person take `Authorization: Bearer <ID token>` from the sign-in
  provider. Routes for a customer's server (the AI gateway under `/api/v1`) take an organization
  API key, as `Authorization: Bearer <key>` or `X-Api-Key: <key>`
  ([accounts](../modules/accounts-admin.md)). Routes under `/api/public` need neither.
- **Organization**: routes under `/api/orgs/{org_id}` act for the organization in the path. Routes
  under `/api/cms` and `/api/engage/staff` act for the caller's organization, named in the
  `X-Org-Id` header when they belong to several.
- **Errors**: an error answers `{"error": {"type": ..., "message": ...}}`, and every answer carries
  an `X-Request-Id` header to quote when reporting a problem. A request that fails validation
  answers 422.
- **Optional routes**: payments, the AI gateway, the paywall and the public story routes only exist
  when their settings are present ([settings](../settings.md)).

## Contents

- [/api/billing](#apibilling) (1)
- [/api/cms](#apicms) (46)
- [/api/email](#apiemail) (2)
- [/api/engage](#apiengage) (21)
- [/api/events](#apievents) (2)
- [/api/feedback](#apifeedback) (1)
- [/api/flags](#apiflags) (1)
- [/api/health](#apihealth) (1)
- [/api/hits](#apihits) (1)
- [/api/invites](#apiinvites) (1)
- [/api/kv](#apikv) (2)
- [/api/leads](#apileads) (3)
- [/api/legal](#apilegal) (2)
- [/api/me](#apime) (20)
- [/api/notes](#apinotes) (2)
- [/api/orgs](#apiorgs) (67)
- [/api/paywall](#apipaywall) (4)
- [/api/public](#apipublic) (17)
- [/api/ready](#apiready) (1)
- [/api/v1](#apiv1) (4)
- [/api/webhooks](#apiwebhooks) (1)
- [Schemas](#schemas)

## /api/billing

- [GET /api/billing/plans](#get-apibillingplans)

### GET /api/billing/plans

**Plans**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [PlanOut](#planout) |

## /api/cms

- [GET /api/cms/bulk/export](#get-apicmsbulkexport)
- [POST /api/cms/bulk/import](#post-apicmsbulkimport)
- [GET /api/cms/calendar](#get-apicmscalendar)
- [GET /api/cms/calendar.csv](#get-apicmscalendarcsv)
- [GET /api/cms/calendar.ics](#get-apicmscalendarics)
- [GET /api/cms/complaints](#get-apicmscomplaints)
- [GET /api/cms/complaints/report](#get-apicmscomplaintsreport)
- [GET /api/cms/complaints/report.csv](#get-apicmscomplaintsreportcsv)
- [GET /api/cms/complaints/{complaint_id}](#get-apicmscomplaintscomplaint_id)
- [POST /api/cms/complaints/{complaint_id}/acknowledge](#post-apicmscomplaintscomplaint_idacknowledge)
- [POST /api/cms/complaints/{complaint_id}/assign](#post-apicmscomplaintscomplaint_idassign)
- [POST /api/cms/complaints/{complaint_id}/escalate](#post-apicmscomplaintscomplaint_idescalate)
- [POST /api/cms/complaints/{complaint_id}/notes](#post-apicmscomplaintscomplaint_idnotes)
- [POST /api/cms/complaints/{complaint_id}/reject](#post-apicmscomplaintscomplaint_idreject)
- [POST /api/cms/complaints/{complaint_id}/resolve](#post-apicmscomplaintscomplaint_idresolve)
- [POST /api/cms/complaints/{complaint_id}/start](#post-apicmscomplaintscomplaint_idstart)
- [GET /api/cms/items](#get-apicmsitems)
- [POST /api/cms/items](#post-apicmsitems)
- [POST /api/cms/items/from-template](#post-apicmsitemsfrom-template)
- [GET /api/cms/items/{item_id}](#get-apicmsitemsitem_id)
- [POST /api/cms/items/{item_id}/approve](#post-apicmsitemsitem_idapprove)
- [PUT /api/cms/items/{item_id}/assignee](#put-apicmsitemsitem_idassignee)
- [GET /api/cms/items/{item_id}/diff](#get-apicmsitemsitem_iddiff)
- [PUT /api/cms/items/{item_id}/embargo](#put-apicmsitemsitem_idembargo)
- [POST /api/cms/items/{item_id}/notes](#post-apicmsitemsitem_idnotes)
- [POST /api/cms/items/{item_id}/publish](#post-apicmsitemsitem_idpublish)
- [POST /api/cms/items/{item_id}/request-changes](#post-apicmsitemsitem_idrequest-changes)
- [POST /api/cms/items/{item_id}/review](#post-apicmsitemsitem_idreview)
- [POST /api/cms/items/{item_id}/schedule](#post-apicmsitemsitem_idschedule)
- [POST /api/cms/items/{item_id}/submit](#post-apicmsitemsitem_idsubmit)
- [PUT /api/cms/items/{item_id}/topics](#put-apicmsitemsitem_idtopics)
- [POST /api/cms/items/{item_id}/unfreeze](#post-apicmsitemsitem_idunfreeze)
- [POST /api/cms/items/{item_id}/unpublish](#post-apicmsitemsitem_idunpublish)
- [POST /api/cms/items/{item_id}/unschedule](#post-apicmsitemsitem_idunschedule)
- [POST /api/cms/items/{item_id}/variants/{lang}/ready](#post-apicmsitemsitem_idvariantslangready)
- [POST /api/cms/items/{item_id}/variants/{lang}/translate](#post-apicmsitemsitem_idvariantslangtranslate)
- [POST /api/cms/items/{item_id}/versions](#post-apicmsitemsitem_idversions)
- [GET /api/cms/items/{item_id}/versions/{version_id}](#get-apicmsitemsitem_idversionsversion_id)
- [POST /api/cms/items/{item_id}/versions/{version_id}/restore](#post-apicmsitemsitem_idversionsversion_idrestore)
- [GET /api/cms/series](#get-apicmsseries)
- [POST /api/cms/series](#post-apicmsseries)
- [PUT /api/cms/series/{series_id}/items](#put-apicmsseriesseries_iditems)
- [GET /api/cms/templates](#get-apicmstemplates)
- [GET /api/cms/windows](#get-apicmswindows)
- [POST /api/cms/windows](#post-apicmswindows)
- [DELETE /api/cms/windows/{name}](#delete-apicmswindowsname)

### GET /api/cms/bulk/export

**Export**

The organization's stories in the given states. Markdown gives one file per story
(``<slug>.<lang>.md``); JSON gives a single ``stories.json``.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `format` | query | one of `"markdown"`, `"json"` | no | default `"markdown"` |
| `state` | query | array of string or null | no |  |
| `limit` | query | integer | no | at least 1; at most 500; default `500` |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ExportOut](#exportout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/bulk/import

**Import **

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `dry_run` | query | boolean | no | check and report without writing anything; default `true` |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [ImportBody](#importbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ImportOut](#importout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/calendar

**Calendar**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `start` | query | string (date-time) | yes |  |
| `end` | query | string (date-time) | yes |  |
| `state` | query | array of string or null | no | at most 10 items |
| `assignee` | query | string or null | no | at most 100 characters |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [CalendarOut](#calendarout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/calendar.csv

**Calendar Csv**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `start` | query | string (date-time) | yes |  |
| `end` | query | string (date-time) | yes |  |
| `state` | query | array of string or null | no | at most 10 items |
| `assignee` | query | string or null | no | at most 100 characters |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `text/csv`: string |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/calendar.ics

**Calendar Ics**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `start` | query | string (date-time) | yes |  |
| `end` | query | string (date-time) | yes |  |
| `state` | query | array of string or null | no | at most 10 items |
| `assignee` | query | string or null | no | at most 100 characters |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `text/calendar`: string |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/complaints

**Listing**

The organization's complaints, newest first. ``status=open`` keeps those not yet resolved
or rejected.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `status` | query | one of `"open"`, `"received"`, `"acknowledged"`, `"in_progress"`, `"escalated"`, `"resolved"`, `"rejected"` or null | no |  |
| `level` | query | integer or null | no | at least 1; at most 3 |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/complaints/report

**Report**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `month` | query | string | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintReport](#complaintreport) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/complaints/report.csv

**Report Csv**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `month` | query | string | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `text/csv`: string |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/complaints/{complaint_id}

**Read**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintDetail](#complaintdetail) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/complaints/{complaint_id}/acknowledge

**Acknowledge**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (optional): `application/json`: [TextBody](#textbody) or null

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/complaints/{complaint_id}/assign

**Assign**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [AssignBody](#assignbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/complaints/{complaint_id}/escalate

**Escalate**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [TextBody](#textbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/complaints/{complaint_id}/notes

**Note**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [TextBody](#textbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/complaints/{complaint_id}/reject

**Reject**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [TextBody](#textbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/complaints/{complaint_id}/resolve

**Resolve**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [ResolveBody](#resolvebody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/complaints/{complaint_id}/start

**Start**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `complaint_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ComplaintOut](#complaintout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/items

**List Items**

The organization's items, newest first. Repeat ``state`` to filter, e.g.
``?state=in_review`` for the review queue. ``?review_due=true`` lists published stories
whose review date has passed, the longest overdue first.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `state` | query | array of one of `"draft"`, `"in_review"`, `"approved"`, `"scheduled"`, `"published"`, `"unpublished"` or null | no |  |
| `review_due` | query | boolean | no | default `false` |
| `limit` | query | integer | no | at least 1; at most 200; default `50` |
| `offset` | query | integer | no | at least 0; default `0` |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemPage](#itempage) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items

**Create**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [ItemBody](#itembody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/from-template

**Create From Template**

A new item whose first version already has the type's blocks in place.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [FromTemplateBody](#fromtemplatebody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [VersionOut](#versionout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/items/{item_id}

**Read**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemDetail](#itemdetail) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/approve

**Approve**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/cms/items/{item_id}/assignee

**Assign**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [AssigneeBody](#assigneebody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [AssigneeOut](#assigneeout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/items/{item_id}/diff

**Diff**

Compare two versions of the item, block by block.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `from_version` | query | string (uuid) | yes |  |
| `to_version` | query | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [VersionDiff](#versiondiff) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/cms/items/{item_id}/embargo

**Embargo**

Keep a story from readers (lists, pages, feeds) until a time; reviewers only.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [EmbargoBody](#embargobody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/notes

**Note**

A clarification or correction note without a new version.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [CorrectionBody](#correctionbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [NoteRef](#noteref) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/publish

**Publish**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (optional): `application/json`: [CorrectionBody](#correctionbody) or null

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/request-changes

**Changes**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [ReasonBody](#reasonbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/review

**Review**

Decide a due review: ``living`` (a new cycle starts) or ``frozen`` (a public note says so).

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [tsp__cms__api__ReviewBody](#tsp__cms__api__reviewbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/schedule

**Schedule**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [tsp__cms__api__ScheduleBody](#tsp__cms__api__schedulebody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/submit

**Submit**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/cms/items/{item_id}/topics

**Topics**

Replace the story's topics: at most 10, each at most 40 characters, kept in lowercase.
Readers see the change at once, without review.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [TopicsBody](#topicsbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/unfreeze

**Unfreeze**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [ReasonBody](#reasonbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/unpublish

**Unpublish**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [ReasonBody](#reasonbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/unschedule

**Unschedule**

Take a scheduled item off the schedule; it goes back to ``approved``.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ItemOut](#itemout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/variants/{lang}/ready

**Variant Ready**

Mark the latest version in ``lang`` ready to ship. Publish checks such as
``AllVariantsReady`` look at this; saving a new version in ``lang`` makes it a draft
again.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `lang` | path | string | yes | at least 2 characters; at most 35 characters |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [VariantOut](#variantout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/variants/{lang}/translate

**Variant Translate**

Draft ``lang`` by machine-translating the primary language's latest version. The draft
is marked as AI-written with a disclosure, and an editor still marks it ready.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `lang` | path | string | yes | at least 2 characters; at most 35 characters |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [TranslatedOut](#translatedout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/versions

**Save**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [VersionBody](#versionbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [VersionRef](#versionref) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/items/{item_id}/versions/{version_id}

**Read Version**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `version_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [VersionOut](#versionout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/items/{item_id}/versions/{version_id}/restore

**Restore**

Copy an older version into a new draft version; nothing is overwritten.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string (uuid) | yes |  |
| `version_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [VersionRef](#versionref) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/series

**List Series**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [SeriesOut](#seriesout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/series

**Create Series**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [SeriesBody](#seriesbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [SeriesOut](#seriesout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/cms/series/{series_id}/items

**Set Series Items**

Set the series' stories and their order. A story can be in one series only.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `series_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [SeriesItemsBody](#seriesitemsbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SeriesItemsBody](#seriesitemsbody) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/templates

**List Templates**

The story templates: which blocks each type has and which must be filled in to submit.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [TemplateOut](#templateout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/cms/windows

**List Windows**

The organization's restricted-mode windows, the latest to start first.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [WindowOut](#windowout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/cms/windows

**Create Window**

Start a restricted-mode window (reviewers). Times need a timezone; the name must be new.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [WindowBody](#windowbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [WindowOut](#windowout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/cms/windows/{name}

**Delete Window**

Remove a window (reviewers). Its rules stop applying at once.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `name` | path | string | yes | at least 1 characters; at most 100 characters |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/email

- [GET /api/email/unsubscribe](#get-apiemailunsubscribe)
- [POST /api/email/unsubscribe](#post-apiemailunsubscribe)

### GET /api/email/unsubscribe

**Unsubscribe Page**

A confirmation page, not an action: mail scanners follow links and must not unsubscribe people.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `token` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `text/html`: string |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/email/unsubscribe

**Unsubscribe**

Also the RFC 8058 one-click target mail clients POST to.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `token` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `text/plain`: string |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/engage

- [GET /api/engage/items/{item_id}/eligibility](#get-apiengageitemsitem_ideligibility)
- [PUT /api/engage/items/{item_id}/submission](#put-apiengageitemsitem_idsubmission)
- [GET /api/engage/me](#get-apiengageme)
- [GET /api/engage/me/submissions](#get-apiengagemesubmissions)
- [POST /api/engage/onboarding/{step}](#post-apiengageonboardingstep)
- [GET /api/engage/polls](#get-apiengagepolls)
- [GET /api/engage/polls/{poll_id}/aggregate](#get-apiengagepollspoll_idaggregate)
- [POST /api/engage/polls/{poll_id}/answers](#post-apiengagepollspoll_idanswers)
- [GET /api/engage/public/items/{item_id}/submissions](#get-apiengagepublicitemsitem_idsubmissions)
- [GET /api/engage/reactions/{item_id}](#get-apiengagereactionsitem_id)
- [PUT /api/engage/reactions/{item_id}](#put-apiengagereactionsitem_id)
- [POST /api/engage/receipts/{item_id}/ping](#post-apiengagereceiptsitem_idping)
- [GET /api/engage/staff/appeals](#get-apiengagestaffappeals)
- [GET /api/engage/staff/moderation-stats](#get-apiengagestaffmoderation-stats)
- [POST /api/engage/staff/polls](#post-apiengagestaffpolls)
- [POST /api/engage/staff/polls/{poll_id}/close](#post-apiengagestaffpollspoll_idclose)
- [PUT /api/engage/staff/polls/{poll_id}/schedule](#put-apiengagestaffpollspoll_idschedule)
- [GET /api/engage/staff/review-queue](#get-apiengagestaffreview-queue)
- [POST /api/engage/staff/submissions/{submission_id}/appeal](#post-apiengagestaffsubmissionssubmission_idappeal)
- [POST /api/engage/staff/submissions/{submission_id}/review](#post-apiengagestaffsubmissionssubmission_idreview)
- [POST /api/engage/submissions/{submission_id}/appeal](#post-apiengagesubmissionssubmission_idappeal)

### GET /api/engage/items/{item_id}/eligibility

**Eligibility**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string | yes |  |
| `org_id` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EligibilityOut](#eligibilityout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/engage/items/{item_id}/submission

**Submit**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string | yes |  |

Request body (required): `application/json`: [SubmitBody](#submitbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SubmissionRef](#submissionref) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/me

**Me**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EngageMeOut](#engagemeout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/me/submissions

**Mine**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [MySubmission](#mysubmission) |

### POST /api/engage/onboarding/{step}

**Onboarding**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `step` | path | string | yes |  |
| `org_id` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [OnboardingOut](#onboardingout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/polls

**Polls For Item**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | query | string | yes |  |
| `item_id` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [PollOut](#pollout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/polls/{poll_id}/aggregate

**Aggregate**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `poll_id` | path | string (uuid) | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PollAggregate](#pollaggregate) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/engage/polls/{poll_id}/answers

**Answer**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `poll_id` | path | string (uuid) | yes |  |

Request body (required): `application/json`: [AnswerBody](#answerbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [AnswerOut](#answerout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/public/items/{item_id}/submissions

**Public**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string | yes |  |
| `org_id` | query | string | yes |  |
| `side` | query | string or null | no |  |
| `limit` | query | integer | no | default `20` |
| `offset` | query | integer | no | default `0` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PublicTakes](#publictakes) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/reactions/{item_id}

**Mine**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string | yes |  |
| `org_id` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ReactionCounts](#reactioncounts) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/engage/reactions/{item_id}

**React**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string | yes |  |

Request body (required): `application/json`: [ReactionBody](#reactionbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ReactionCounts](#reactioncounts) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/engage/receipts/{item_id}/ping

**Ping**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string | yes |  |

Request body (required): `application/json`: [PingBody](#pingbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PingOut](#pingout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/staff/appeals

**Appeals**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [AppealedSubmission](#appealedsubmission) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/staff/moderation-stats

**Moderation Stats**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `days` | query | integer or null | no | at least 1; at most 3650 |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ModerationStats](#moderationstats) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/engage/staff/polls

**Create Poll**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [PollBody](#pollbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [CreatedPoll](#createdpoll) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/engage/staff/polls/{poll_id}/close

**Close Poll**

Close a poll now and freeze its result.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `poll_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [CreatedPoll](#createdpoll) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/engage/staff/polls/{poll_id}/schedule

**Schedule Poll**

Set when a poll opens and closes. Once it has opened only the closing time can change.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `poll_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [tsp__engage__api__ScheduleBody](#tsp__engage__api__schedulebody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [CreatedPoll](#createdpoll) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/engage/staff/review-queue

**Queue**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `x-org-id` | header | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [QueuedSubmission](#queuedsubmission) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/engage/staff/submissions/{submission_id}/appeal

**Decide Appeal**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `submission_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [AppealDecisionBody](#appealdecisionbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SubmissionRef](#submissionref) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/engage/staff/submissions/{submission_id}/review

**Review**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `submission_id` | path | string (uuid) | yes |  |
| `x-org-id` | header | string or null | no |  |

Request body (required): `application/json`: [tsp__engage__api__ReviewBody](#tsp__engage__api__reviewbody)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SubmissionRef](#submissionref) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/engage/submissions/{submission_id}/appeal

**Appeal**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `submission_id` | path | string (uuid) | yes |  |

Request body (required): `application/json`: [AppealBody](#appealbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [AppealRef](#appealref) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/events

- [POST /api/events](#post-apievents)
- [POST /api/events/identify](#post-apieventsidentify)

### POST /api/events

**Collect**

Request body (required): `application/json`: [EventsIn](#eventsin)

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [EventsStored](#eventsstored) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/events/identify

**Identify**

Request body (required): `application/json`: [IdentifyIn](#identifyin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EventsLinked](#eventslinked) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/feedback

- [POST /api/feedback](#post-apifeedback)

### POST /api/feedback

**Send Feedback**

A bug, an idea or a kind word from a signed-in person. Ten an hour per person.

Request body (required): `application/json`: [FeedbackIn](#feedbackin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [FeedbackOut](#feedbackout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/flags

- [GET /api/flags](#get-apiflags)

### GET /api/flags

**Mine**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: object of boolean |

## /api/health

- [GET /api/health](#get-apihealth)

### GET /api/health

**Health**

Liveness: the process is up. Used by the container health check; touches no dependency.

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [Health](#health) |

## /api/hits

- [GET /api/hits](#get-apihits)

### GET /api/hits

**Hits**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [Hits](#hits) |

## /api/invites

- [POST /api/invites/accept](#post-apiinvitesaccept)

### POST /api/invites/accept

**Accept**

Request body (required): `application/json`: [AcceptIn](#acceptin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [AcceptedOut](#acceptedout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/kv

- [GET /api/kv/{key}](#get-apikvkey)
- [PUT /api/kv/{key}](#put-apikvkey)

### GET /api/kv/{key}

**Get Kv**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `key` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [KvOut](#kvout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/kv/{key}

**Put Kv**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `key` | path | string | yes |  |

Request body (required): `application/json`: [KvIn](#kvin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [KvKey](#kvkey) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/leads

- [POST /api/leads](#post-apileads)
- [GET /api/leads/confirm](#get-apileadsconfirm)
- [POST /api/leads/confirm](#post-apileadsconfirm)

### POST /api/leads

**Join**

Request body (required): `application/json`: [JoinIn](#joinin)

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [LeadStatus](#leadstatus) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/leads/confirm

**Confirm Page**

Asks first: mail scanners open links, and a scanner must not confirm someone's signup.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `token` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `text/html`: string |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/leads/confirm

**Confirm**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `token` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [LeadStatus](#leadstatus) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/legal

- [GET /api/legal/config](#get-apilegalconfig)
- [GET /api/legal/documents](#get-apilegaldocuments)

### GET /api/legal/config

**Config**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [LegalConfigOut](#legalconfigout) |

### GET /api/legal/documents

**Documents**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [LegalDocumentsOut](#legaldocumentsout) |

## /api/me

- [GET /api/me](#get-apime)
- [PATCH /api/me](#patch-apime)
- [POST /api/me/attribution](#post-apimeattribution)
- [GET /api/me/consents](#get-apimeconsents)
- [POST /api/me/consents](#post-apimeconsents)
- [GET /api/me/delete](#get-apimedelete)
- [POST /api/me/delete](#post-apimedelete)
- [POST /api/me/delete/cancel](#post-apimedeletecancel)
- [PUT /api/me/devices](#put-apimedevices)
- [DELETE /api/me/devices/{token}](#delete-apimedevicestoken)
- [GET /api/me/digest-preferences](#get-apimedigest-preferences)
- [PUT /api/me/digest-preferences](#put-apimedigest-preferences)
- [GET /api/me/email-preferences](#get-apimeemail-preferences)
- [PUT /api/me/email-preferences](#put-apimeemail-preferences)
- [POST /api/me/export](#post-apimeexport)
- [GET /api/me/export/{request_id}](#get-apimeexportrequest_id)
- [PUT /api/me/language](#put-apimelanguage)
- [GET /api/me/notifications](#get-apimenotifications)
- [POST /api/me/notifications/read](#post-apimenotificationsread)
- [GET /api/me/referral](#get-apimereferral)

### GET /api/me

**Me**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [MeOut](#meout) |

### PATCH /api/me

**Update Me**

Request body (required): `application/json`: [tsp__accounts__api__ProfileIn](#tsp__accounts__api__profilein)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ProfileOut](#profileout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/me/attribution

**Attribute**

First-touch attribution and referral credit, sent once after sign-up.

Request body (required): `application/json`: [AttributionIn](#attributionin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [AttributionOut](#attributionout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/me/consents

**My Consents**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ConsentStatusOut](#consentstatusout) |

### POST /api/me/consents

**Accept**

Request body (required): `application/json`: [AcceptBody](#acceptbody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [ConsentsAcceptedOut](#consentsacceptedout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/me/delete

**Delete Status**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [AccountDeletionStatusOut](#accountdeletionstatusout) |

### POST /api/me/delete

**Delete**

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [AccountDeletionOut](#accountdeletionout) |

### POST /api/me/delete/cancel

**Delete Cancel**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [DeletionCancelledOut](#deletioncancelledout) |

### PUT /api/me/devices

**Add Device**

Request body (required): `application/json`: [DeviceIn](#devicein)

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/me/devices/{token}

**Remove Device**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `token` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/me/digest-preferences

**Get Digest Prefs**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [DigestPrefs](#digestprefs) |

### PUT /api/me/digest-preferences

**Put Digest Prefs**

Replaces the reader's digest topics and send time. It is not consent: that is
``/me/email-preferences``.

Request body (required): `application/json`: [DigestPrefs](#digestprefs)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [DigestPrefs](#digestprefs) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/me/email-preferences

**Get Prefs**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EmailPreferencesOut](#emailpreferencesout) |

### PUT /api/me/email-preferences

**Put Prefs**

Request body (required): `application/json`: [PrefsIn](#prefsin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EmailPreferencesOut](#emailpreferencesout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/me/export

**Export**

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [DataExportOut](#dataexportout) |

### GET /api/me/export/{request_id}

**Export Status**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `request_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [DataExportOut](#dataexportout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/me/language

**Set Language**

Request body (required): `application/json`: [LanguageIn](#languagein)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [LanguageOut](#languageout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/me/notifications

**Notifications**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `unread` | query | boolean | no | default `false` |
| `limit` | query | integer | no | at least 1; at most 100; default `30` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [NotificationsOut](#notificationsout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/me/notifications/read

**Read**

Request body (required): `application/json`: [ReadIn](#readin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [MarkedReadOut](#markedreadout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/me/referral

**My Referral**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ReferralOut](#referralout) |

## /api/notes

- [GET /api/notes](#get-apinotes)
- [POST /api/notes](#post-apinotes)

### GET /api/notes

**List Notes**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [NoteOut](#noteout) |

### POST /api/notes

**Add Note**

Request body (required): `application/json`: [NoteIn](#notein)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [NoteOut](#noteout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/orgs

- [GET /api/orgs](#get-apiorgs)
- [POST /api/orgs](#post-apiorgs)
- [PATCH /api/orgs/{org_id}](#patch-apiorgsorg_id)
- [DELETE /api/orgs/{org_id}](#delete-apiorgsorg_id)
- [GET /api/orgs/{org_id}/api-keys](#get-apiorgsorg_idapi-keys)
- [POST /api/orgs/{org_id}/api-keys](#post-apiorgsorg_idapi-keys)
- [DELETE /api/orgs/{org_id}/api-keys/{key_id}](#delete-apiorgsorg_idapi-keyskey_id)
- [GET /api/orgs/{org_id}/billing](#get-apiorgsorg_idbilling)
- [POST /api/orgs/{org_id}/billing/cancel](#post-apiorgsorg_idbillingcancel)
- [POST /api/orgs/{org_id}/billing/checkout](#post-apiorgsorg_idbillingcheckout)
- [POST /api/orgs/{org_id}/billing/confirm](#post-apiorgsorg_idbillingconfirm)
- [GET /api/orgs/{org_id}/billing/profile](#get-apiorgsorg_idbillingprofile)
- [PUT /api/orgs/{org_id}/billing/profile](#put-apiorgsorg_idbillingprofile)
- [GET /api/orgs/{org_id}/crawl/sources](#get-apiorgsorg_idcrawlsources)
- [POST /api/orgs/{org_id}/crawl/sources](#post-apiorgsorg_idcrawlsources)
- [PATCH /api/orgs/{org_id}/crawl/sources/{source_id}](#patch-apiorgsorg_idcrawlsourcessource_id)
- [DELETE /api/orgs/{org_id}/crawl/sources/{source_id}](#delete-apiorgsorg_idcrawlsourcessource_id)
- [GET /api/orgs/{org_id}/crawl/sources/{source_id}/changes](#get-apiorgsorg_idcrawlsourcessource_idchanges)
- [GET /api/orgs/{org_id}/crawl/sources/{source_id}/pages](#get-apiorgsorg_idcrawlsourcessource_idpages)
- [POST /api/orgs/{org_id}/crawl/sources/{source_id}/recrawl](#post-apiorgsorg_idcrawlsourcessource_idrecrawl)
- [GET /api/orgs/{org_id}/crawl/sources/{source_id}/summary](#get-apiorgsorg_idcrawlsourcessource_idsummary)
- [GET /api/orgs/{org_id}/files](#get-apiorgsorg_idfiles)
- [POST /api/orgs/{org_id}/files](#post-apiorgsorg_idfiles)
- [DELETE /api/orgs/{org_id}/files/{file_id}](#delete-apiorgsorg_idfilesfile_id)
- [POST /api/orgs/{org_id}/files/{file_id}/complete](#post-apiorgsorg_idfilesfile_idcomplete)
- [GET /api/orgs/{org_id}/files/{file_id}/download](#get-apiorgsorg_idfilesfile_iddownload)
- [GET /api/orgs/{org_id}/invites](#get-apiorgsorg_idinvites)
- [POST /api/orgs/{org_id}/invites](#post-apiorgsorg_idinvites)
- [DELETE /api/orgs/{org_id}/invites/{invite_id}](#delete-apiorgsorg_idinvitesinvite_id)
- [GET /api/orgs/{org_id}/invoices](#get-apiorgsorg_idinvoices)
- [GET /api/orgs/{org_id}/invoices/{invoice_id}/pdf](#get-apiorgsorg_idinvoicesinvoice_idpdf)
- [GET /api/orgs/{org_id}/members](#get-apiorgsorg_idmembers)
- [PATCH /api/orgs/{org_id}/members/{sub}](#patch-apiorgsorg_idmemberssub)
- [DELETE /api/orgs/{org_id}/members/{sub}](#delete-apiorgsorg_idmemberssub)
- [POST /api/orgs/{org_id}/members/{sub}/offboard](#post-apiorgsorg_idmemberssuboffboard)
- [POST /api/orgs/{org_id}/members/{sub}/reactivate](#post-apiorgsorg_idmemberssubreactivate)
- [POST /api/orgs/{org_id}/members/{sub}/suspend](#post-apiorgsorg_idmemberssubsuspend)
- [GET /api/orgs/{org_id}/sso](#get-apiorgsorg_idsso)
- [PUT /api/orgs/{org_id}/sso](#put-apiorgsorg_idsso)
- [PATCH /api/orgs/{org_id}/sso](#patch-apiorgsorg_idsso)
- [DELETE /api/orgs/{org_id}/sso](#delete-apiorgsorg_idsso)
- [GET /api/orgs/{org_id}/sso/domains](#get-apiorgsorg_idssodomains)
- [POST /api/orgs/{org_id}/sso/domains](#post-apiorgsorg_idssodomains)
- [DELETE /api/orgs/{org_id}/sso/domains/{domain}](#delete-apiorgsorg_idssodomainsdomain)
- [POST /api/orgs/{org_id}/sso/domains/{domain}/verify](#post-apiorgsorg_idssodomainsdomainverify)
- [GET /api/orgs/{org_id}/storage/quota](#get-apiorgsorg_idstoragequota)
- [POST /api/orgs/{org_id}/transfer-ownership](#post-apiorgsorg_idtransfer-ownership)
- [GET /api/orgs/{org_id}/usage](#get-apiorgsorg_idusage)
- [GET /api/orgs/{org_id}/usage/budget](#get-apiorgsorg_idusagebudget)
- [PUT /api/orgs/{org_id}/usage/budget](#put-apiorgsorg_idusagebudget)
- [GET /api/orgs/{org_id}/usage/statement](#get-apiorgsorg_idusagestatement)
- [GET /api/orgs/{org_id}/vector/collections](#get-apiorgsorg_idvectorcollections)
- [POST /api/orgs/{org_id}/vector/collections](#post-apiorgsorg_idvectorcollections)
- [GET /api/orgs/{org_id}/vector/documents](#get-apiorgsorg_idvectordocuments)
- [POST /api/orgs/{org_id}/vector/documents](#post-apiorgsorg_idvectordocuments)
- [DELETE /api/orgs/{org_id}/vector/documents/{document_id}](#delete-apiorgsorg_idvectordocumentsdocument_id)
- [POST /api/orgs/{org_id}/vector/search](#post-apiorgsorg_idvectorsearch)
- [GET /api/orgs/{org_id}/webhook-deliveries](#get-apiorgsorg_idwebhook-deliveries)
- [POST /api/orgs/{org_id}/webhook-deliveries/{delivery_id}/resend](#post-apiorgsorg_idwebhook-deliveriesdelivery_idresend)
- [GET /api/orgs/{org_id}/webhooks](#get-apiorgsorg_idwebhooks)
- [POST /api/orgs/{org_id}/webhooks](#post-apiorgsorg_idwebhooks)
- [GET /api/orgs/{org_id}/webhooks/events](#get-apiorgsorg_idwebhooksevents)
- [DELETE /api/orgs/{org_id}/webhooks/{endpoint_id}](#delete-apiorgsorg_idwebhooksendpoint_id)
- [POST /api/orgs/{org_id}/webhooks/{endpoint_id}/disable](#post-apiorgsorg_idwebhooksendpoint_iddisable)
- [POST /api/orgs/{org_id}/webhooks/{endpoint_id}/enable](#post-apiorgsorg_idwebhooksendpoint_idenable)
- [POST /api/orgs/{org_id}/webhooks/{endpoint_id}/rotate](#post-apiorgsorg_idwebhooksendpoint_idrotate)
- [POST /api/orgs/{org_id}/webhooks/{endpoint_id}/test](#post-apiorgsorg_idwebhooksendpoint_idtest)

### GET /api/orgs

**List Orgs**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [OrgOut](#orgout) |

### POST /api/orgs

**Create Org**

Request body (required): `application/json`: [OrgIn](#orgin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [OrgMembership](#orgmembership) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PATCH /api/orgs/{org_id}

**Rename Org**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [OrgIn](#orgin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [OrgMembership](#orgmembership) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}

**Delete Org**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/api-keys

**List Keys**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [ApiKeyOut](#apikeyout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/api-keys

**Create Key**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [KeyIn](#keyin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [NewApiKeyOut](#newapikeyout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/api-keys/{key_id}

**Revoke Key**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `key_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/billing

**Overview**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [BillingOut](#billingout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/billing/cancel

**Cancel**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [CancelIn](#cancelin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [CancelOut](#cancelout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/billing/checkout

**Checkout**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [CheckoutIn](#checkoutin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [CheckoutOut](#checkoutout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/billing/confirm

**Confirm**

UX only: tells the browser the callback was genuine. Access is granted by the webhook.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [ConfirmIn](#confirmin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ConfirmOut](#confirmout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/billing/profile

**Get Profile**

The organization's billing details, or null before any are saved.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [BillingProfile](#billingprofile) or null |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/orgs/{org_id}/billing/profile

**Put Profile**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [tsp__payments__api__ProfileIn](#tsp__payments__api__profilein)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ProfileSaved](#profilesaved) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/crawl/sources

**List Sources**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [SourceOut](#sourceout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/crawl/sources

**Create**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [SourceIn](#sourcein)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [SourceOut](#sourceout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PATCH /api/orgs/{org_id}/crawl/sources/{source_id}

**Patch**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `source_id` | path | string | yes |  |

Request body (required): `application/json`: [SourcePatch](#sourcepatch)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SourceOut](#sourceout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/crawl/sources/{source_id}

**Delete**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `source_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [Deleting](#deleting) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/crawl/sources/{source_id}/changes

**Changes**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `source_id` | path | string | yes |  |
| `since` | query | string (date-time) or null | no |  |
| `limit` | query | integer | no | default `100` |

Request body (optional): `application/json`: array of string or null

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [PageOut](#pageout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/crawl/sources/{source_id}/pages

**Pages**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `source_id` | path | string | yes |  |
| `status` | query | string or null | no |  |
| `limit` | query | integer | no | default `100` |
| `offset` | query | integer | no | default `0` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [PageOut](#pageout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/crawl/sources/{source_id}/recrawl

**Recrawl**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `source_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [Queued](#queued) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/crawl/sources/{source_id}/summary

**Summary**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `source_id` | path | string | yes |  |
| `since` | query | string (date-time) or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SourceSummary](#sourcesummary) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/files

**List Files**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `limit` | query | integer | no | at least 1; at most 500; default `200` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [FileList](#filelist) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/files

**Request Upload**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [UploadIn](#uploadin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [UploadTicket](#uploadticket) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/files/{file_id}

**Delete**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `file_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/files/{file_id}/complete

**Complete**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `file_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [UploadDone](#uploaddone) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/files/{file_id}/download

**Download**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `file_id` | path | string | yes |  |
| `ttl` | query | integer or null | no | Seconds the link should last, at most the default; at least 1 |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [DownloadLink](#downloadlink) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/invites

**Pending Invites**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [PendingInviteOut](#pendinginviteout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/invites

**Invite**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [InviteIn](#invitein)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [InviteOut](#inviteout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/invites/{invite_id}

**Revoke Invite**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `invite_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/invoices

**Invoices**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [InvoiceOut](#invoiceout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/invoices/{invoice_id}/pdf

**Invoice Pdf**

A short-lived link to the invoice's PDF (JSON, not the PDF itself).

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `invoice_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [InvoicePdf](#invoicepdf) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/members

**Members**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [MemberOut](#memberout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PATCH /api/orgs/{org_id}/members/{sub}

**Change Role**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `sub` | path | string | yes |  |

Request body (required): `application/json`: [RoleIn](#rolein)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [RoleOut](#roleout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/members/{sub}

**Remove**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `sub` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/members/{sub}/offboard

**Offboard**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `sub` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [OffboardOut](#offboardout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/members/{sub}/reactivate

**Reactivate**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `sub` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/members/{sub}/suspend

**Suspend**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `sub` | path | string | yes |  |

Request body (required): `application/json`: [SuspendIn](#suspendin)

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/sso

**Get Sso**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SsoConnectionOut](#ssoconnectionout) or null |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/orgs/{org_id}/sso

**Put Sso**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [SsoConnectionIn](#ssoconnectionin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SsoConnectionOut](#ssoconnectionout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PATCH /api/orgs/{org_id}/sso

**Switch Sso**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [SsoSwitchesIn](#ssoswitchesin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SsoConnectionOut](#ssoconnectionout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/sso

**Delete Sso**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/sso/domains

**List Domains**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [SsoDomainOut](#ssodomainout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/sso/domains

**Add Domain**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [SsoDomainIn](#ssodomainin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [SsoDomainOut](#ssodomainout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/sso/domains/{domain}

**Remove Domain**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `domain` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/sso/domains/{domain}/verify

**Verify Domain**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `domain` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SsoDomainOut](#ssodomainout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/storage/quota

**Quota**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [QuotaReport](#quotareport) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/transfer-ownership

**Transfer Ownership**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [TransferIn](#transferin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [RoleOut](#roleout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/usage

**Usage**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `days` | query | integer | no | at least 1; at most 366; default `30` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [UsageSummary](#usagesummary) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/usage/budget

**Get Budget**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [BudgetOut](#budgetout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### PUT /api/orgs/{org_id}/usage/budget

**Put Budget**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [BudgetIn](#budgetin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [BudgetOut](#budgetout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/usage/statement

**Usage Statement**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `period` | query | string or null | no | YYYY-MM, UTC; the current month if left out |
| `format` | query | string | no | matches `^(json\|csv)$`; default `"json"` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [UsageStatement](#usagestatement) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/vector/collections

**List Collections**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [CollectionOut](#collectionout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/vector/collections

**Create Collection**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [CollectionIn](#collectionin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [CollectionOut](#collectionout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/vector/documents

**List Documents**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `collection` | query | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [DocumentOut](#documentout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/vector/documents

**Add Document**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [DocumentIn](#documentin)

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [DocumentAccepted](#documentaccepted) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/vector/documents/{document_id}

**Delete Document**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `document_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/vector/search

**Search**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [SearchIn](#searchin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SearchOut](#searchout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/webhook-deliveries

**Deliveries**

Newest first. Page back by passing the last id you got as ``before``.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `endpoint_id` | query | string or null | no |  |
| `status` | query | string or null | no | pending, delivered or failed |
| `event` | query | string or null | no |  |
| `before` | query | string or null | no | a delivery id: only older deliveries |
| `limit` | query | integer | no | at least 1; at most 200; default `50` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [DeliveryOut](#deliveryout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/webhook-deliveries/{delivery_id}/resend

**Resend**

Send a failed delivery again, with the same event id, as a new delivery.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `delivery_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [DeliveryQueued](#deliveryqueued) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/webhooks

**List Endpoints**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: array of [EndpointOut](#endpointout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/webhooks

**Add Endpoint**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

Request body (required): `application/json`: [EndpointIn](#endpointin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [EndpointCreated](#endpointcreated) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/orgs/{org_id}/webhooks/events

**Events**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EventsOut](#eventsout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### DELETE /api/orgs/{org_id}/webhooks/{endpoint_id}

**Remove Endpoint**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `endpoint_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 204 | Successful Response | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/webhooks/{endpoint_id}/disable

**Disable**

Turn the endpoint off: no new events, and its waiting deliveries fail.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `endpoint_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EndpointOut](#endpointout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/webhooks/{endpoint_id}/enable

**Enable**

Turn the endpoint back on and clear its failure count.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `endpoint_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EndpointOut](#endpointout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/webhooks/{endpoint_id}/rotate

**Rotate**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `endpoint_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SecretOut](#secretout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/orgs/{org_id}/webhooks/{endpoint_id}/test

**Send Test**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | path | string | yes |  |
| `endpoint_id` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 202 | Successful Response | `application/json`: [DeliveryQueued](#deliveryqueued) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/paywall

- [POST /api/paywall/gifts](#post-apipaywallgifts)
- [POST /api/paywall/read](#post-apipaywallread)
- [GET /api/paywall/status](#get-apipaywallstatus)
- [POST /api/paywall/unlock](#post-apipaywallunlock)

### POST /api/paywall/gifts

**Gift**

Request body (required): `application/json`: [GiftIn](#giftin)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [GiftOut](#giftout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/paywall/read

**Read**

Request body (required): `application/json`: [ItemIn](#itemin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [AccessOut](#accessout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/paywall/status

**Status**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `org_id` | query | string | yes |  |
| `item` | query | string | yes |  |
| `type` | query | string | no | default `"article"` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [AccessOut](#accessout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/paywall/unlock

**Unlock**

Request body (required): `application/json`: [ItemIn](#itemin)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [UnlockOut](#unlockout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/public

- [POST /api/public/cms/complaints](#post-apipubliccmscomplaints)
- [GET /api/public/cms/corrections](#get-apipubliccmscorrections)
- [GET /api/public/cms/corrections.rss](#get-apipubliccmscorrectionsrss)
- [GET /api/public/cms/items/{slug}/corrections](#get-apipubliccmsitemsslugcorrections)
- [GET /api/public/cms/items/{slug}/corrections.rss](#get-apipubliccmsitemsslugcorrectionsrss)
- [GET /api/public/cms/months](#get-apipubliccmsmonths)
- [GET /api/public/cms/series/{slug}](#get-apipubliccmsseriesslug)
- [GET /api/public/cms/stories](#get-apipubliccmsstories)
- [GET /api/public/cms/stories.atom](#get-apipubliccmsstoriesatom)
- [GET /api/public/cms/stories.json](#get-apipubliccmsstoriesjson)
- [GET /api/public/cms/stories.rss](#get-apipubliccmsstoriesrss)
- [GET /api/public/cms/stories/{slug}](#get-apipubliccmsstoriesslug)
- [GET /api/public/cms/stories/{slug}/related](#get-apipubliccmsstoriesslugrelated)
- [GET /api/public/cms/topics](#get-apipubliccmstopics)
- [GET /api/public/engage/polls/{poll_id}/history](#get-apipublicengagepollspoll_idhistory)
- [GET /api/public/engage/reactions/{item_id}](#get-apipublicengagereactionsitem_id)
- [GET /api/public/sso/route](#get-apipublicssoroute)

### POST /api/public/cms/complaints

**Intake**

Request body (required): `application/json`: [IntakeBody](#intakebody)

| Status | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: [ComplaintReceipt](#complaintreceipt) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/corrections

**Feed**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [CorrectionsLog](#correctionslog) |

### GET /api/public/cms/corrections.rss

**Feed Rss**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/rss+xml`: string |
| 304 | The reader's copy is current (ETag or Last-Modified matched) | (none) |

### GET /api/public/cms/items/{slug}/corrections

**Item Log**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `slug` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [CorrectionsLog](#correctionslog) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/items/{slug}/corrections.rss

**Item Rss**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `slug` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/rss+xml`: string |
| 304 | The reader's copy is current (ETag or Last-Modified matched) | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/months

**Months**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `topic` | query | array of string or null | no | at most 20 items |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PublicMonths](#publicmonths) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/series/{slug}

**Series**

A series and its published stories in order; unpublished parts are left out.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `slug` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PublicSeries](#publicseries) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/stories

**Stories**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `type` | query | array of string or null | no |  |
| `topic` | query | array of string or null | no | at most 20 items |
| `q` | query | string or null | no | words that must all appear, in the primary language; at most 200 characters |
| `month` | query | string or null | no | matches `^(19\|20\|21)\d{2}-(0[1-9]\|1[0-2])$` |
| `limit` | query | integer | no | at least 1; at most 50; default `20` |
| `offset` | query | integer | no | at least 0; default `0` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PublicStoryPage](#publicstorypage) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/stories.atom

**Stories Atom**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `topic` | query | array of string or null | no | at most 20 items |
| `lang` | query | string or null | no | only stories published in this language; at most 20 characters |
| `limit` | query | integer | no | at least 1; at most 100; default `30` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/atom+xml`: string |
| 304 | The reader's copy is current (ETag or Last-Modified matched) | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/stories.json

**Stories Json**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `topic` | query | array of string or null | no | at most 20 items |
| `lang` | query | string or null | no | only stories published in this language; at most 20 characters |
| `limit` | query | integer | no | at least 1; at most 100; default `30` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/feed+json`: string |
| 304 | The reader's copy is current (ETag or Last-Modified matched) | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/stories.rss

**Stories Rss**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `topic` | query | array of string or null | no | at most 20 items |
| `lang` | query | string or null | no | only stories published in this language; at most 20 characters |
| `limit` | query | integer | no | at least 1; at most 100; default `30` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/rss+xml`: string |
| 304 | The reader's copy is current (ETag or Last-Modified matched) | (none) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/stories/{slug}

**Story**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `slug` | path | string | yes |  |
| `lang` | query | string or null | no |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PublicStory](#publicstory) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/stories/{slug}/related

**Related**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `slug` | path | string | yes |  |
| `limit` | query | integer | no | at least 1; at most 12; default `3` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PublicStoryList](#publicstorylist) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/cms/topics

**Topics**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PublicTopics](#publictopics) |

### GET /api/public/engage/polls/{poll_id}/history

**History**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `poll_id` | path | string (uuid) | yes |  |
| `limit` | query | integer | no | at least 1; at most 1000; default `168` |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [PollSeries](#pollseries) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/engage/reactions/{item_id}

**Public Counts**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `item_id` | path | string | yes |  |
| `org_id` | query | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ReactionCounts](#reactioncounts) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/public/sso/route

**Sso Route**

Where an address signs in, for an email-first sign-in page. Says only the provider name
and whether it is required, never which organization.

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `email` | query | string | yes | at least 3 characters; at most 320 characters |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [SsoRouteOut](#ssorouteout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/ready

- [GET /api/ready](#get-apiready)

### GET /api/ready

**Ready**

Readiness: every configured dependency answers.

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [Readiness](#readiness) |
| 503 | A dependency did not answer | `application/json`: [Readiness](#readiness) |

## /api/v1

- [POST /api/v1/chat/completions](#post-apiv1chatcompletions)
- [POST /api/v1/embeddings](#post-apiv1embeddings)
- [GET /api/v1/models](#get-apiv1models)
- [POST /api/v1/retrieve](#post-apiv1retrieve)

### POST /api/v1/chat/completions

**Chat**

Request body (required): `application/json`: [GatewayChatRequest](#gatewaychatrequest)

| Status | Meaning | Body |
|---|---|---|
| 200 | The completion; with `stream: true`, server-sent `ChatCompletionChunk` events ending in `[DONE]` (with `retrieval`, the first one carries `sources`) | `application/json`: [GatewayChatResponse](#gatewaychatresponse); `text/event-stream`: string |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### POST /api/v1/embeddings

**Embeddings**

Request body (required): `application/json`: [EmbeddingRequest](#embeddingrequest)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [EmbeddingList](#embeddinglist) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

### GET /api/v1/models

**Models**

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [ModelList](#modellist) |

### POST /api/v1/retrieve

**Retrieve**

Request body (required): `application/json`: [RetrieveRequest](#retrieverequest)

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [RetrieveResponse](#retrieveresponse) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## /api/webhooks

- [POST /api/webhooks/{provider}](#post-apiwebhooksprovider)

### POST /api/webhooks/{provider}

**Webhook**

| Parameter | In | Type | Required | Notes |
|---|---|---|---|---|
| `provider` | path | string | yes |  |

| Status | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: [WebhookOut](#webhookout) |
| 422 | Validation Error | `application/json`: [HTTPValidationError](#httpvalidationerror) |

## Schemas

### AcceptBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `documents` | object of string | yes |  |

### AcceptIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `token` | string | yes | at least 20 characters; at most 200 characters |

### AcceptedOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `org_id` | string | yes |  |
| `role` | string | yes |  |

### AccessOut

Whether this reader may read the item now, and why.

| Field | Type | Required | Notes |
|---|---|---|---|
| `allowed` | boolean | yes |  |
| `reason` | one of `"entitled"`, `"free_quota"`, `"gift"`, `"unlocked"`, `"crawler"`, `"wall"`, `"open"` | yes | entitled (subscriber), free_quota, gift, unlocked, crawler, open (no policy applies) or wall |
| `remaining` | integer | yes | further new items this reader may open in the window; -1 when not metered |
| `require_account` | boolean | yes | the wall here asks for a free account |
| `wall` | one of `"hard"`, `"soft"` | yes |  |

### AccountDeletionOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `scheduled_for` | string (date-time) or null | yes |  |
| `status` | string | yes |  |

### AccountDeletionStatusOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `pending` | boolean | yes |  |
| `scheduled_for` | string (date-time) or null | yes |  |

### AnswerBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `phase` | string | yes |  |
| `picks` | array of integer or null | no | Option numbers, on single and multiple choice polls |
| `x` | number or null | no |  |
| `y` | number or null | no |  |

### AnswerOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `points` | integer | yes |  |
| `shift` | array or null | yes | at least 2 items; at most 2 items |

### ApiKeyOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `last_used_at` | string (date-time) or null | yes |  |
| `name` | string | yes |  |
| `prefix` | string | yes |  |
| `revoked_at` | string (date-time) or null | yes |  |
| `scopes` | array of string | yes |  |

### AppealBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | at least 3 characters; at most 320 characters |
| `message` | string | yes | at least 1 characters; at most 3000 characters |
| `name` | string | yes | at least 1 characters; at most 200 characters |

### AppealDecisionBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `resolution` | string | yes | at least 1 characters; at most 3000 characters |
| `upheld` | boolean | yes |  |

### AppealRef

| Field | Type | Required | Notes |
|---|---|---|---|
| `reference` | string | yes |  |

### AppealedSubmission

| Field | Type | Required | Notes |
|---|---|---|---|
| `appeal` | string | yes | The complaint's text, with the reader's message |
| `appealed_at` | string (date-time) | yes |  |
| `body` | string | yes |  |
| `complaint_id` | string | yes | The complaints desk entry the appeal opened |
| `id` | string | yes |  |
| `item_id` | string | yes |  |
| `reasons` | array | yes | Why the take was rejected |
| `reference` | string | yes | The reference the reader was given |
| `side` | string | yes |  |

### AssignBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `assignee` | string | yes | at least 1 characters; at most 200 characters |

### AssigneeBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `assignee` | string or null | no | at most 100 characters |

### AssigneeOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `assignee` | string or null | yes |  |

### AttributionIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `attribution` | object | no | default `{}` |
| `referral_code` | string or null | no | at most 16 characters |

### AttributionOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `attribution_saved` | boolean | yes |  |
| `referral_credited` | boolean | yes |  |

### BillingOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `cancel_at_period_end` | boolean | no | The subscription is set to end at valid_until and not renew; default `false` |
| `credits` | integer | yes | Prepaid credit balance |
| `features` | object | yes |  |
| `grace_ends_at` | string (date-time) or null | no | A renewal failed: access continues until then, then the plan ends |
| `plan` | string or null | yes |  |
| `subscription_status` | string or null | yes |  |
| `valid_until` | string (date-time) or null | yes |  |

### BillingProfile

| Field | Type | Required | Notes |
|---|---|---|---|
| `address` | string | yes |  |
| `city` | string or null | yes |  |
| `country` | string | yes |  |
| `email` | string | yes |  |
| `gstin` | string or null | yes |  |
| `legal_name` | string | yes |  |
| `pincode` | string or null | yes |  |
| `state_code` | string or null | yes |  |

### BlockChange

A run of body blocks that differs: ``replace`` (old blocks became new ones), ``delete``
(old blocks are gone, ``new`` is empty) or ``insert`` (``old`` is empty).

| Field | Type | Required | Notes |
|---|---|---|---|
| `new` | array of object | yes |  |
| `old` | array of object | yes |  |
| `op` | one of `"replace"`, `"delete"`, `"insert"` | yes |  |

### BudgetIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `monthly_credits` | integer or null | yes | Credits per month, or null to remove it; more than 0.0 |

### BudgetOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `monthly_credits` | integer or null | yes |  |

### CalendarEntryOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `assignee` | string or null | yes |  |
| `id` | string | yes |  |
| `kind` | one of `"planned"`, `"published"`, `"created"` | yes |  |
| `slug` | string | yes |  |
| `state` | string | yes |  |
| `title` | string | yes |  |
| `type` | string | yes |  |
| `when` | string (date-time) | yes |  |

### CalendarOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `entries` | array of [CalendarEntryOut](#calendarentryout) | yes |  |

### CancelIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `at_cycle_end` | boolean | no | default `true` |

### CancelOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `cancel_at_period_end` | boolean | yes |  |
| `status` | string | yes |  |

### ChatToolCall

| Field | Type | Required | Notes |
|---|---|---|---|
| `function` | [FunctionCall](#functioncall) | yes |  |
| `id` | string | no |  |
| `type` | string | no | default `"function"` |

### CheckoutIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `coupon` | string or null | no | A coupon code; one-time plans and credit packs only |
| `plan_code` | string | yes |  |
| `provider` | string or null | no |  |

### CheckoutOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `checkout` | object | yes | Hand to the provider's browser SDK (Razorpay) or redirect to its url (Stripe) |
| `kind` | string | yes | order or subscription |
| `provider` | string | yes |  |

### Choice

| Field | Type | Required | Notes |
|---|---|---|---|
| `finish_reason` | string or null | no | default `"stop"` |
| `index` | integer | no | default `0` |
| `message` | [ChoiceMessage](#choicemessage) | yes |  |

### ChoiceMessage

| Field | Type | Required | Notes |
|---|---|---|---|
| `content` | string or null | no |  |
| `role` | string | no | default `"assistant"` |
| `tool_calls` | array of [ChatToolCall](#chattoolcall) or null | no |  |

### Citation

| Field | Type | Required | Notes |
|---|---|---|---|
| `doc_id` | string | yes |  |
| `end` | integer | yes |  |
| `quoted_text` | string | yes |  |
| `start` | integer | yes |  |

### CollectionIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `embed_model` | string or null | no |  |
| `name` | string | yes | at least 1 characters; at most 80 characters |

### CollectionOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `embed_model` | string | yes |  |
| `id` | string | yes |  |
| `name` | string | yes |  |

### ComplaintDetail

| Field | Type | Required | Notes |
|---|---|---|---|
| `ack_due_at` | string (date-time) or null | yes |  |
| `acknowledged_at` | string (date-time) or null | yes |  |
| `assigned_to` | string or null | yes |  |
| `category` | string | yes |  |
| `closed_at` | string (date-time) or null | yes |  |
| `complainant_name` | string | yes |  |
| `correction_id` | string or null | yes |  |
| `email` | string | yes |  |
| `events` | array of [ComplaintEvent](#complaintevent) | yes |  |
| `id` | string | yes |  |
| `item_id` | string or null | yes |  |
| `level` | integer | yes |  |
| `message` | string | yes |  |
| `received_at` | string (date-time) | yes |  |
| `reference` | string | yes |  |
| `resolution` | string or null | yes |  |
| `resolve_due_at` | string (date-time) or null | yes |  |
| `status` | string | yes |  |

### ComplaintEvent

| Field | Type | Required | Notes |
|---|---|---|---|
| `actor` | string | yes |  |
| `at` | string (date-time) | yes |  |
| `kind` | string | yes |  |
| `note` | string or null | yes |  |

### ComplaintOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `ack_due_at` | string (date-time) or null | yes |  |
| `acknowledged_at` | string (date-time) or null | yes |  |
| `assigned_to` | string or null | yes |  |
| `category` | string | yes |  |
| `closed_at` | string (date-time) or null | yes |  |
| `correction_id` | string or null | yes |  |
| `id` | string | yes |  |
| `item_id` | string or null | yes |  |
| `level` | integer | yes |  |
| `received_at` | string (date-time) | yes |  |
| `reference` | string | yes |  |
| `resolve_due_at` | string (date-time) or null | yes |  |
| `status` | string | yes |  |

### ComplaintReceipt

| Field | Type | Required | Notes |
|---|---|---|---|
| `reference` | string | yes |  |

### ComplaintReport

| Field | Type | Required | Notes |
|---|---|---|---|
| `by_category` | object of integer | yes |  |
| `by_status` | object of integer | yes |  |
| `escalated` | integer | yes |  |
| `median_days_to_resolve` | number or null | yes |  |
| `median_hours_to_acknowledge` | number or null | yes |  |
| `month` | string | yes |  |
| `total` | integer | yes |  |

### ConfirmIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `order_id` | string or null | no |  |
| `payment_id` | string | yes |  |
| `provider` | string or null | no |  |
| `signature` | string | yes |  |
| `subscription_id` | string or null | no |  |

### ConfirmOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `verified` | boolean | yes |  |

### ConsentStatusOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `required` | array of [StaleDocument](#staledocument) | yes | Documents to accept again, at this version |
| `up_to_date` | boolean | yes |  |

### ConsentsAcceptedOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `accepted` | object of string | yes |  |

### CookieCategory

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `required` | boolean | yes |  |

### CorrectionBody

Required when the item is already published: what changed, for readers.

| Field | Type | Required | Notes |
|---|---|---|---|
| `internal_note` | string | no | default `""` |
| `kind` | string or null | no |  |
| `public_note` | string or null | no |  |

### CorrectionsLog

| Field | Type | Required | Notes |
|---|---|---|---|
| `corrections` | array of [PublicCorrection](#publiccorrection) | yes |  |

### CountBytes

| Field | Type | Required | Notes |
|---|---|---|---|
| `bytes` | integer | yes |  |
| `files` | integer | yes |  |

### CreatedPoll

| Field | Type | Required | Notes |
|---|---|---|---|
| `axes` | object | yes |  |
| `closes_at` | string (date-time) or null | yes |  |
| `frozen_at` | string (date-time) or null | no | When the poll closed and its result was frozen |
| `id` | string | yes |  |
| `item_id` | string | yes |  |
| `kind` | string | yes |  |
| `opens_at` | string (date-time) or null | yes |  |

### DataExportOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `status` | string | yes | pending, completed, failed or cancelled |
| `url` | string or null | yes | A download link once the export is ready, for an hour |

### DayUsage

| Field | Type | Required | Notes |
|---|---|---|---|
| `credits` | integer | yes |  |
| `day` | string | yes |  |
| `errors` | integer | no | default `0` |
| `requests` | integer | yes |  |

### Deleting

| Field | Type | Required | Notes |
|---|---|---|---|
| `deleting` | boolean | yes |  |

### DeletionCancelledOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `cancelled` | boolean | yes |  |

### DeliveryOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `attempts` | integer | yes |  |
| `created_at` | string (date-time) | yes |  |
| `delivered_at` | string (date-time) or null | yes |  |
| `endpoint_id` | string | yes |  |
| `event` | string | yes |  |
| `event_id` | string | yes | The event's id, sent as Webhook-Id; a resend keeps it |
| `id` | string | yes |  |
| `last_error` | string or null | yes |  |
| `last_status` | integer or null | yes |  |
| `next_attempt_at` | string (date-time) or null | yes |  |
| `status` | string | yes | pending, delivered or failed |

### DeliveryQueued

| Field | Type | Required | Notes |
|---|---|---|---|
| `delivery_id` | string | yes |  |

### DeviceIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `platform` | string | yes | matches `^(android\|ios\|web)$` |
| `token` | string | yes | at least 10 characters; at most 4096 characters |

### DigestPrefs

| Field | Type | Required | Notes |
|---|---|---|---|
| `send_hour` | integer or null | no | Local hour the digest should arrive at; at least 0.0; at most 23.0 |
| `topics` | array of string | no | Digest topics the reader wants; empty means everything; at most 10 items |
| `tz` | string or null | no | IANA zone of send_hour; at most 64 characters |

### DocumentAccepted

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `status` | string | yes | pending until the document is chunked and embedded |
| `title` | string | yes |  |

### DocumentIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `collection` | string | yes |  |
| `file_id` | string or null | no |  |
| `metadata` | object | no | default `{}` |
| `text` | string or null | no | at most 2000000 characters |
| `title` | string | no | at most 300 characters; default `""` |

### DocumentOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `created_at` | string (date-time) | yes |  |
| `error` | string or null | yes |  |
| `id` | string | yes |  |
| `status` | string | yes |  |
| `title` | string | yes |  |

### DownloadLink

| Field | Type | Required | Notes |
|---|---|---|---|
| `url` | string | yes | A short-lived signed link to the file |

### EligibilityOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `ok` | boolean | yes |  |
| `onboarding_remaining` | array of string | yes |  |
| `reasons` | array of string | yes | not_signed_in, not_subscribed, onboarding_incomplete or not_read |

### EmailPreferencesOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string or null | yes | The account's verified email, if it has one |
| `lang` | string or null | no | Language chosen for marketing mail |
| `marketing` | boolean | yes |  |

### EmbargoBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `until` | string (date-time) or null | no | timezone-aware time to show the story from; empty lifts it |

### EmbeddingData

| Field | Type | Required | Notes |
|---|---|---|---|
| `embedding` | array of number | yes |  |
| `index` | integer | yes |  |
| `object` | `"embedding"` | no | default `"embedding"` |

### EmbeddingList

Answer of ``POST /v1/embeddings``, in the OpenAI shape.

| Field | Type | Required | Notes |
|---|---|---|---|
| `data` | array of [EmbeddingData](#embeddingdata) | yes |  |
| `model` | string | yes |  |
| `object` | `"list"` | no | default `"list"` |
| `usage` | [EmbeddingUsage](#embeddingusage) | yes |  |

### EmbeddingRequest

Body of ``POST /v1/embeddings`` (OpenAI shape, plus ``input_type`` for retrieval models).

| Field | Type | Required | Notes |
|---|---|---|---|
| `dimensions` | integer or null | no | at least 1.0 |
| `input` | string or array of string | yes | at most 256 items |
| `input_type` | one of `"document"`, `"query"` | no | default `"document"` |
| `model` | string | yes | at least 1 characters |

### EmbeddingUsage

| Field | Type | Required | Notes |
|---|---|---|---|
| `prompt_tokens` | integer | yes |  |
| `total_tokens` | integer | yes |  |

### EndpointCreated

| Field | Type | Required | Notes |
|---|---|---|---|
| `created_at` | string (date-time) | yes |  |
| `description` | string | yes |  |
| `disabled_at` | string (date-time) or null | no | When it was turned off; null: on |
| `disabled_reason` | string or null | no |  |
| `events` | array of string | yes |  |
| `id` | string | yes |  |
| `secret` | string | yes | Signing secret; shown only now |
| `secret_hint` | string | yes | The last four characters of the signing secret |
| `url` | string | yes |  |

### EndpointIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `description` | string | no | at most 200 characters; default `""` |
| `events` | array of string | yes | Event names, or ['*']; at least 1 items; at most 50 items |
| `url` | string | yes | https URL that receives the events; at most 2000 characters |

### EndpointOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `created_at` | string (date-time) | yes |  |
| `description` | string | yes |  |
| `disabled_at` | string (date-time) or null | no | When it was turned off; null: on |
| `disabled_reason` | string or null | no |  |
| `events` | array of string | yes |  |
| `id` | string | yes |  |
| `secret_hint` | string | yes | The last four characters of the signing secret |
| `url` | string | yes |  |

### EngageMeOut

The reader's private history with one publisher (polls cover every publisher).

| Field | Type | Required | Notes |
|---|---|---|---|
| `badges` | array of string | yes |  |
| `onboarding` | [OnboardingState](#onboardingstate) | yes |  |
| `points` | integer | yes |  |
| `polls` | array of [PollHistory](#pollhistory) | yes |  |
| `reads` | integer | yes | items finished with this publisher |
| `streak` | [StreakOut](#streakout) | yes |  |

### EventsIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `events` | array of object | yes | at most 50 items |

### EventsLinked

| Field | Type | Required | Notes |
|---|---|---|---|
| `linked` | integer | yes |  |

### EventsOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `events` | array of string or null | yes | Events endpoints may subscribe to; null: any |

### EventsStored

| Field | Type | Required | Notes |
|---|---|---|---|
| `stored` | integer | yes |  |

### ExportFile

| Field | Type | Required | Notes |
|---|---|---|---|
| `content` | string | yes |  |
| `path` | string | yes |  |

### ExportOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `count` | integer | yes |  |
| `files` | array of [ExportFile](#exportfile) | yes |  |
| `format` | one of `"markdown"`, `"json"` | yes |  |

### FeedbackIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | string | no | bug, idea, praise or other; default `"other"` |
| `message` | string | yes | at most 2200 characters |
| `path` | string or null | no | page it was sent from; only the path is kept; at most 2000 characters |

### FeedbackOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | integer | yes |  |
| `status` | string | yes | received |

### FileList

| Field | Type | Required | Notes |
|---|---|---|---|
| `allowed_types` | array of string | yes |  |
| `files` | array of [FileOut](#fileout) | yes | Ready files, newest first |
| `max_bytes` | integer | yes | The largest file accepted |
| `quota_bytes` | integer | yes |  |
| `used_bytes` | integer | yes | Bytes counted against the quota, pending uploads included |

### FileOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `content_type` | string | yes |  |
| `created_at` | string (date-time) | yes |  |
| `filename` | string | yes |  |
| `id` | string | yes |  |
| `size` | integer | yes |  |

### FromTemplateBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `primary_lang` | string | no | default `"en"` |
| `slug` | string | yes | at least 1 characters; at most 200 characters; matches `^[a-z0-9][a-z0-9-]*$` |
| `title` | string | no | at most 300 characters; default `""` |
| `type` | string | yes |  |

### FunctionCall

| Field | Type | Required | Notes |
|---|---|---|---|
| `arguments` | string | yes |  |
| `name` | string | yes |  |

### GatewayChatRequest

Body of ``POST /v1/chat/completions`` on the gateway: the OpenAI shape plus ``retrieval``.

| Field | Type | Required | Notes |
|---|---|---|---|
| `max_tokens` | integer or null | no |  |
| `messages` | array of object | yes | at least 1 items |
| `model` | string | no | default `"auto"` |
| `retrieval` | [Retrieval](#retrieval) or null | no | Search this collection with the last user message and give the model the hits as numbered sources; needs the `retrieve` scope |
| `stream` | boolean | no | default `false` |
| `temperature` | number or null | no |  |
| `tool_choice` | string or object or null | no |  |
| `tools` | array of object or null | no |  |

### GatewayChatResponse

| Field | Type | Required | Notes |
|---|---|---|---|
| `choices` | array of [Choice](#choice) | yes |  |
| `citations` | array of [Citation](#citation) or null | no |  |
| `created` | integer | no |  |
| `id` | string | no |  |
| `model` | string | yes |  |
| `object` | string | no | default `"chat.completion"` |
| `routed_via` | string or null | no |  |
| `sources` | array of [Source](#source) or null | no | The sources given to the model, when `retrieval` was set |
| `usage` | [Usage](#usage) or null | no |  |

### GiftIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `days` | integer | no | at least 1.0; at most 30.0; default `7` |
| `item_id` | string | yes | at least 1 characters; at most 200 characters |
| `max_uses` | integer | no | at least 1.0; at most 20.0; default `3` |
| `org_id` | string | yes |  |
| `type` | string | no | at most 40 characters; default `"article"` |

### GiftOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `token` | string | yes | add as ?g=<token> to the item's link |

### HTTPValidationError

| Field | Type | Required | Notes |
|---|---|---|---|
| `detail` | array of [ValidationError](#validationerror) | no |  |

### Health

| Field | Type | Required | Notes |
|---|---|---|---|
| `status` | string | yes |  |

### Hits

| Field | Type | Required | Notes |
|---|---|---|---|
| `hits` | integer | yes |  |

### IdentifyIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `anonymous_id` | string | yes |  |

### ImportBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `files` | array of [ImportFile](#importfile) | yes | one Markdown file per story, or JSON files each holding items; at least 1 items; at most 500 items |
| `format` | one of `"markdown"`, `"json"` | yes |  |

### ImportFile

| Field | Type | Required | Notes |
|---|---|---|---|
| `content` | string | yes | at most 2000000 characters |
| `path` | string | no | a name for messages, e.g. the file name; at most 300 characters; default `""` |

### ImportOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `created` | integer | yes |  |
| `dry_run` | boolean | yes |  |
| `errors` | integer | yes |  |
| `ok` | boolean | yes |  |
| `rows` | array of [ImportRow](#importrow) | yes |  |
| `unchanged` | integer | yes |  |
| `updated` | integer | yes |  |

### ImportRow

| Field | Type | Required | Notes |
|---|---|---|---|
| `action` | one of `"create"`, `"update"`, `"unchanged"`, `"error"` | yes |  |
| `message` | string | yes |  |
| `slug` | string | yes |  |

### IntakeBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `body` | string | yes | at least 10 characters; at most 5000 characters |
| `captcha_token` | string or null | no | at most 4000 characters |
| `category` | string | yes |  |
| `email` | string | yes | at least 3 characters; at most 320 characters |
| `item_slug` | string or null | no | at most 200 characters |
| `name` | string | yes | at least 1 characters; at most 200 characters |
| `website` | string | no | default `""` |

### InviteIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string (email) | yes |  |
| `role` | string | no | default `"member"` |

### InviteOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes |  |
| `expires_at` | string (date-time) | yes |  |
| `id` | string | yes |  |
| `role` | string | yes |  |
| `token` | string | yes | Shown once: email it to the invitee or copy the link |

### InvoiceOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `currency` | string | yes |  |
| `id` | string | yes |  |
| `issued_at` | string (date-time) | yes |  |
| `kind` | string | yes | invoice or credit_note |
| `number` | string | yes |  |
| `total` | integer | yes | Minor units |

### InvoicePdf

| Field | Type | Required | Notes |
|---|---|---|---|
| `url` | string or null | yes | A short-lived link to the PDF, or null if none was made |

### ItemBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `primary_lang` | string | no | default `"en"` |
| `slug` | string | yes | at least 1 characters; at most 200 characters; matches `^[a-z0-9][a-z0-9-]*$` |
| `type` | string | yes |  |

### ItemDetail

| Field | Type | Required | Notes |
|---|---|---|---|
| `current_version_id` | string or null | yes |  |
| `embargo_until` | string (date-time) or null | no | hidden from readers until then |
| `frozen_at` | string (date-time) or null | yes |  |
| `frozen_reason` | string or null | yes |  |
| `id` | string | yes |  |
| `lang` | string | yes |  |
| `lifecycle` | string | yes |  |
| `publish_at` | string (date-time) or null | yes |  |
| `published_version_id` | string or null | yes |  |
| `review_due_at` | string (date-time) or null | yes |  |
| `slug` | string | yes |  |
| `state` | string | yes |  |
| `topics` | array of string | yes |  |
| `type` | string | yes |  |
| `variants` | array of [VariantOut](#variantout) | yes |  |
| `versions` | array of [VersionSummary](#versionsummary) | yes |  |

### ItemIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `item_id` | string | yes | at least 1 characters; at most 200 characters |
| `org_id` | string | yes |  |
| `type` | string | no | at most 40 characters; default `"article"` |

### ItemOut

An item as the editor API returns it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `current_version_id` | string or null | yes |  |
| `embargo_until` | string (date-time) or null | no | hidden from readers until then |
| `frozen_at` | string (date-time) or null | yes |  |
| `frozen_reason` | string or null | yes |  |
| `id` | string | yes |  |
| `lang` | string | yes |  |
| `lifecycle` | string | yes |  |
| `publish_at` | string (date-time) or null | yes |  |
| `published_version_id` | string or null | yes |  |
| `review_due_at` | string (date-time) or null | yes |  |
| `slug` | string | yes |  |
| `state` | string | yes |  |
| `topics` | array of string | yes |  |
| `type` | string | yes |  |

### ItemPage

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | array of [ItemSummary](#itemsummary) | yes |  |
| `total` | integer | yes |  |

### ItemSummary

A row of the items list: the item plus its current version's title and when it was saved.

| Field | Type | Required | Notes |
|---|---|---|---|
| `current_version_id` | string or null | yes |  |
| `embargo_until` | string (date-time) or null | no | hidden from readers until then |
| `frozen_at` | string (date-time) or null | yes |  |
| `frozen_reason` | string or null | yes |  |
| `id` | string | yes |  |
| `lang` | string | yes |  |
| `lifecycle` | string | yes |  |
| `publish_at` | string (date-time) or null | yes |  |
| `published_version_id` | string or null | yes |  |
| `review_due_at` | string (date-time) or null | yes |  |
| `slug` | string | yes |  |
| `state` | string | yes |  |
| `title` | string | yes |  |
| `topics` | array of string | yes |  |
| `type` | string | yes |  |
| `updated_at` | string (date-time) or null | yes |  |

### JoinIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `attribution` | object | no | default `{}` |
| `captcha_token` | string or null | no |  |
| `consent` | boolean | no | default `false` |
| `email` | string | yes | at most 254 characters |
| `source` | string or null | no | at most 60 characters |
| `website` | string | no | default `""` |

### KeyIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | at least 1 characters; at most 80 characters |
| `scopes` | array of string | no | default `[]` |

### KindUsage

| Field | Type | Required | Notes |
|---|---|---|---|
| `credits` | integer | yes |  |
| `kind` | string | yes |  |
| `requests` | integer | yes |  |

### KvIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `value` | any | yes |  |

### KvKey

| Field | Type | Required | Notes |
|---|---|---|---|
| `key` | string | yes |  |

### KvOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `key` | string | yes |  |
| `value` | any | yes |  |

### LanguageIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `language` | string | yes | A language code such as en or hi; matches `^[a-z]{2,3}$` |

### LanguageOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `language` | string | yes |  |

### LargestFile

| Field | Type | Required | Notes |
|---|---|---|---|
| `filename` | string | yes |  |
| `id` | string | yes |  |
| `size` | integer | yes |  |

### LeadStatus

| Field | Type | Required | Notes |
|---|---|---|---|
| `status` | string | yes | check_your_inbox after joining, confirmed after confirming |

### LegalConfigOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `consent_required` | array of string | yes | Ids of the documents a user must accept |
| `cookie_categories` | array of [CookieCategory](#cookiecategory) | yes |  |
| `documents` | object of [LegalDocumentRef](#legaldocumentref) | yes |  |

### LegalDocumentOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `requires_consent` | boolean | yes |  |
| `title` | string | yes |  |
| `url` | string | yes |  |
| `version` | string | yes |  |

### LegalDocumentRef

| Field | Type | Required | Notes |
|---|---|---|---|
| `title` | string | yes |  |
| `url` | string | yes |  |
| `version` | string | yes |  |

### LegalDocumentsOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `documents` | array of [LegalDocumentOut](#legaldocumentout) | yes |  |

### MarkedReadOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `marked` | integer | yes |  |

### MeOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string or null | yes | Set only when the identity provider verified it |
| `language` | string or null | no | The interface language they chose, or null to follow the browser |
| `name` | string or null | yes |  |
| `organizations` | array of [OrgMembership](#orgmembership) | yes |  |
| `sub` | string | yes |  |

### MeanShift

| Field | Type | Required | Notes |
|---|---|---|---|
| `dx` | number | yes |  |
| `dy` | number or null | yes |  |
| `n` | integer | yes |  |

### MemberOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string or null | yes |  |
| `name` | string or null | yes |  |
| `role` | string | yes | owner, admin or member |
| `sub` | string | yes |  |
| `suspended` | boolean | no | Locked out until reactivated; default `false` |

### ModelEntry

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `object` | `"model"` | no | default `"model"` |
| `owned_by` | string | yes | The provider that serves the model |

### ModelList

Answer of ``GET /v1/models``, in the OpenAI shape.

| Field | Type | Required | Notes |
|---|---|---|---|
| `data` | array of [ModelEntry](#modelentry) | yes |  |
| `object` | `"list"` | no | default `"list"` |

### ModelUsage

| Field | Type | Required | Notes |
|---|---|---|---|
| `credits` | integer | yes |  |
| `errors` | integer | no | default `0` |
| `model` | string | yes |  |
| `p50_ms` | integer or null | no |  |
| `p95_ms` | integer or null | no |  |
| `requests` | integer | yes |  |
| `tokens_in` | integer | no | default `0` |
| `tokens_out` | integer | no | default `0` |

### ModerationStats

| Field | Type | Required | Notes |
|---|---|---|---|
| `appeals_decided` | integer | yes |  |
| `decided_reviews` | integer | yes |  |
| `median_seconds_to_decide` | number or null | yes | From the take being sent to a person deciding it |
| `moderators` | array of [ModeratorRow](#moderatorrow) | yes |  |
| `oldest_waiting_seconds` | number or null | yes |  |
| `open_appeals` | integer | yes |  |
| `overturn_rate` | number or null | yes | Share of decided appeals that were upheld |
| `waiting` | integer | yes | Takes held for a person |

### ModeratorRow

| Field | Type | Required | Notes |
|---|---|---|---|
| `accepted` | integer | yes |  |
| `appeals` | integer | yes | Appeals this person decided |
| `rejected` | integer | yes |  |
| `reviews` | integer | yes |  |
| `sub` | string | yes | The reviewer's subject id |
| `upheld` | integer | yes | Of those, decided for the reader |

### MonthCount

| Field | Type | Required | Notes |
|---|---|---|---|
| `count` | integer | yes |  |
| `month` | string | yes | as 2026-12, in the publication's time zone |

### MySubmission

One of the reader's own takes, with any publisher, and where moderation stands.

| Field | Type | Required | Notes |
|---|---|---|---|
| `appeal` | string or null | yes | the appeal's complaint id, once appealed |
| `body` | string | yes |  |
| `id` | string | yes |  |
| `item_id` | string | yes |  |
| `needs_review` | boolean | yes |  |
| `points` | integer | yes |  |
| `reasons` | array of string | yes | why it was rejected, or flagged for a person |
| `side` | string | yes |  |
| `status` | string | yes | pending, accepted, rejected or appealed |

### NewApiKeyOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `key` | string | yes | Shown once; only its hash is stored |
| `name` | string | yes |  |
| `scopes` | array of string | yes |  |

### NoteIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | yes | at least 1 characters; at most 2000 characters |

### NoteOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | integer | yes |  |
| `text` | string | yes |  |

### NoteRef

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `kind` | string | yes |  |

### NotificationOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `body` | string | yes |  |
| `created_at` | string (date-time) | yes |  |
| `id` | integer | yes |  |
| `kind` | string | yes |  |
| `read` | boolean | yes |  |
| `title` | string | yes |  |
| `url` | string or null | yes |  |

### NotificationsOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | array of [NotificationOut](#notificationout) | yes |  |
| `unread` | integer | yes | Unread notifications in all, not only on this page |

### OffboardOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `keys_revoked` | integer | yes |  |

### OnboardingOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `points` | integer | yes |  |
| `remaining` | array of string | yes |  |

### OnboardingState

| Field | Type | Required | Notes |
|---|---|---|---|
| `done` | array of string | yes |  |
| `remaining` | array of string | yes |  |

### OrgIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | at least 2 characters; at most 80 characters |

### OrgMembership

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `name` | string | yes |  |
| `role` | string | yes | owner, admin or member |
| `slug` | string | yes |  |

### OrgOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `name` | string | yes |  |
| `plan` | string | yes |  |
| `role` | string | yes | owner, admin or member |
| `slug` | string | yes |  |

### PageOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `change` | string or null | no | new, changed, unchanged or gone |
| `changed_at` | string (date-time) or null | no |  |
| `depth` | integer | yes |  |
| `document_id` | string or null | yes | The vector document made from the page, if any |
| `error` | string or null | yes |  |
| `fetched_at` | string (date-time) or null | yes |  |
| `final_url` | string or null | yes |  |
| `http_status` | integer or null | yes |  |
| `id` | string | yes |  |
| `status` | string | yes |  |
| `url` | string | yes |  |

### PendingInviteOut

An invite that has not been accepted, revoked or expired. The token is never listed.

| Field | Type | Required | Notes |
|---|---|---|---|
| `created_at` | string (date-time) | yes |  |
| `email` | string | yes |  |
| `expires_at` | string (date-time) | yes |  |
| `id` | string | yes |  |
| `role` | string | yes |  |

### PingBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `dwell` | number | yes | at least 0.0; at most 86400.0 |
| `org_id` | string | yes |  |
| `reached_end` | boolean | no | default `false` |
| `scroll` | number | yes | at least 0.0; at most 1.0 |

### PingOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `badges` | array of string | yes |  |
| `points` | integer | yes |  |
| `read` | boolean | yes |  |
| `streak_week_met` | boolean | yes |  |

### PlanOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `amount` | integer | yes | Price in minor units (paise, cents), tax inclusive |
| `code` | string | yes |  |
| `credits` | integer or null | yes |  |
| `currency` | string | yes |  |
| `features` | object | yes |  |
| `interval` | string or null | yes | month or year, for subscriptions |
| `kind` | string | yes | subscription, one_time or credit_pack |
| `name` | string | yes |  |

### PollAggregate

Histograms of ``bins`` buckets per axis (a list on one axis, rows of y by columns of x on
two). On a choice poll ``before`` and ``after`` count the picks of each option, and
``mean_shift.dx`` is the share of readers whose picks changed. Each part is null while fewer
than ``min_k`` people are behind it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `after` | array of integer or array of array of integer or null | yes |  |
| `before` | array of integer or array of array of integer or null | yes |  |
| `mean_shift` | [MeanShift](#meanshift) or null | yes |  |
| `min_k` | integer | yes |  |
| `n_after` | integer | yes |  |
| `n_before` | integer | yes |  |

### PollAnswer

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | string (date-time) | yes |  |
| `picks` | array of integer or null | no |  |
| `x` | number | yes |  |
| `y` | number or null | no |  |

### PollAnswers

The reader's own answers; None until given.

| Field | Type | Required | Notes |
|---|---|---|---|
| `after` | [PollAnswer](#pollanswer) or null | no |  |
| `before` | [PollAnswer](#pollanswer) or null | no |  |

### PollBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `axes` | object | yes |  |
| `closes_at` | string (date-time) or null | no |  |
| `item_id` | string | yes | at least 1 characters; at most 200 characters |
| `kind` | string | yes |  |
| `opens_at` | string (date-time) or null | no |  |

### PollHistory

One poll the reader answered, with any publisher.

| Field | Type | Required | Notes |
|---|---|---|---|
| `after` | [PollAnswer](#pollanswer) or null | no |  |
| `before` | [PollAnswer](#pollanswer) or null | no |  |
| `poll_id` | string | yes |  |
| `shift` | array or null | yes | (dx, dy) from before to after, once both are answered; dy is null on one axis; at least 2 items; at most 2 items |

### PollOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `axes` | object | yes |  |
| `closes_at` | string (date-time) or null | yes |  |
| `id` | string | yes |  |
| `kind` | string | yes |  |
| `mine` | [PollAnswers](#pollanswers) | yes |  |
| `opens_at` | string (date-time) or null | yes |  |
| `shift` | array or null | yes | (dx, dy) from before to after, once both are answered; dy is null on one axis; at least 2 items; at most 2 items |

### PollSeries

A poll's aggregate hour by hour, oldest first, for a chart. Each part is null while fewer
than ``min_k`` people were behind it, exactly as in the live aggregate.

| Field | Type | Required | Notes |
|---|---|---|---|
| `min_k` | integer | yes |  |
| `poll_id` | string | yes |  |
| `snapshots` | array of [PollSnapshotOut](#pollsnapshotout) | yes |  |

### PollSnapshotOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `after` | array of integer or array of array of integer or null | yes |  |
| `at` | string (date-time) | yes |  |
| `before` | array of integer or array of array of integer or null | yes |  |
| `mean_shift` | [MeanShift](#meanshift) or null | yes |  |
| `n_after` | integer | yes |  |
| `n_before` | integer | yes |  |

### PrefsIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `lang` | string or null | no | Language for marketing mail; left out, the stored choice stays; at most 16 characters; matches `^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$` |
| `marketing` | boolean | yes |  |

### PresignedPost

| Field | Type | Required | Notes |
|---|---|---|---|
| `fields` | object of string | yes | Form fields to send before the file, unchanged |
| `url` | string | yes | Post the file here as multipart form data |

### ProfileOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string or null | yes |  |
| `sub` | string | yes |  |

### ProfileSaved

| Field | Type | Required | Notes |
|---|---|---|---|
| `gstin` | string or null | yes |  |
| `state_code` | string or null | yes |  |

### PublicCorrection

One entry of the public corrections and updates log. Never carries the internal note.

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | string (date-time) | yes |  |
| `from_version` | string or null | yes |  |
| `id` | string | yes |  |
| `kind` | string | yes | correction, clarification or update |
| `note` | string | yes |  |
| `slug` | string | yes |  |
| `title` | string | yes |  |
| `to_version` | string or null | yes |  |
| `type` | string | yes |  |

### PublicMonths

| Field | Type | Required | Notes |
|---|---|---|---|
| `months` | array of [MonthCount](#monthcount) | yes | newest first |

### PublicSeries

| Field | Type | Required | Notes |
|---|---|---|---|
| `description` | string | yes |  |
| `slug` | string | yes |  |
| `stories` | array of [PublicStorySummary](#publicstorysummary) | yes | published stories only, in series order |
| `title` | string | yes |  |

### PublicStory

A published story as readers see it: never a draft, the internal notes or who saved it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `access` | [StoryAccess](#storyaccess) or null | no | the access check's decision; absent when the app has none |
| `author_kind` | string | yes | human, ai or mixed |
| `body` | array of object | yes | every block, or the first few when preview |
| `disclosures` | array of object | yes |  |
| `id` | string | yes |  |
| `lang` | string | yes |  |
| `langs` | array of string | yes | languages it is published in, the primary one first |
| `preview` | boolean | no | default `false` |
| `published_at` | string (date-time) or null | yes |  |
| `reading_seconds` | integer | yes |  |
| `slug` | string | yes |  |
| `summary` | string | yes |  |
| `title` | string | yes |  |
| `topics` | array of string | yes |  |
| `type` | string | yes |  |
| `updated_at` | string (date-time) | yes | when the published version was saved |
| `version_id` | string | yes |  |

### PublicStoryList

| Field | Type | Required | Notes |
|---|---|---|---|
| `stories` | array of [PublicStorySummary](#publicstorysummary) | yes |  |

### PublicStoryPage

| Field | Type | Required | Notes |
|---|---|---|---|
| `stories` | array of [PublicStorySummary](#publicstorysummary) | yes |  |
| `total` | integer | yes |  |

### PublicStorySummary

A published story in a list, in its primary language.

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `lang` | string | yes |  |
| `published_at` | string (date-time) or null | yes |  |
| `reading_seconds` | integer | yes |  |
| `slug` | string | yes |  |
| `summary` | string | yes |  |
| `title` | string | yes |  |
| `topics` | array of string | yes |  |
| `type` | string | yes |  |

### PublicTake

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | string (date-time) or null | yes |  |
| `author` | string | yes |  |
| `body` | string | yes |  |
| `id` | string | yes |  |
| `points` | integer | yes |  |
| `side` | string | yes |  |

### PublicTakes

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | array of [PublicTake](#publictake) | yes |  |
| `total` | integer | yes |  |

### PublicTopics

| Field | Type | Required | Notes |
|---|---|---|---|
| `topics` | array of [TopicCount](#topiccount) | yes | the most used first |

### Queued

| Field | Type | Required | Notes |
|---|---|---|---|
| `queued` | boolean | yes |  |

### QueuedSubmission

| Field | Type | Required | Notes |
|---|---|---|---|
| `body` | string | yes |  |
| `id` | string | yes |  |
| `item_id` | string | yes |  |
| `reasons` | array | yes | Why moderation held it for review |
| `scores` | object | yes | The moderation scores, by category |
| `side` | string | yes |  |

### QuotaReport

| Field | Type | Required | Notes |
|---|---|---|---|
| `by_type` | array of [TypeUse](#typeuse) | yes |  |
| `free_bytes` | integer | yes |  |
| `largest` | array of [LargestFile](#largestfile) | yes | The biggest ready files, so an owner can free space |
| `pending` | [CountBytes](#countbytes) | yes |  |
| `percent_used` | number | yes |  |
| `quota_bytes` | integer | yes |  |
| `ready` | [CountBytes](#countbytes) | yes |  |
| `used_bytes` | integer | yes |  |

### ReactionBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | string | yes | at least 1 characters; at most 40 characters |
| `org_id` | string | yes |  |

### ReactionCounts

| Field | Type | Required | Notes |
|---|---|---|---|
| `counts` | object of integer | yes | Every configured kind, with how many readers chose it |
| `mine` | string or null | no | The signed-in reader's own reaction |

### ReadIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `ids` | array of integer or null | no |  |

### Readiness

| Field | Type | Required | Notes |
|---|---|---|---|
| `checks` | object of string | yes | ok or fail for each configured dependency |
| `status` | string | yes | ok, or degraded when a dependency did not answer |

### ReasonBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `reason` | string | yes | at least 1 characters |

### ReferralOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes |  |
| `referred` | integer | yes |  |

### ResolveBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `correction_id` | string (uuid) or null | no |  |
| `correction_kind` | string or null | no |  |
| `correction_note` | string or null | no |  |
| `resolution` | string | yes | at least 1 characters; at most 5000 characters |

### Retrieval

``retrieval`` on a chat request: ground the answer in one of the organization's collections.

| Field | Type | Required | Notes |
|---|---|---|---|
| `collection` | string | yes | at least 1 characters; at most 80 characters |
| `filter` | object or null | no | Exact matches on document metadata |
| `k` | integer | no | at least 1.0; at most 20.0; default `5` |

### RetrieveRequest

Body of ``POST /v1/retrieve``: search one of the organization's vector collections.

| Field | Type | Required | Notes |
|---|---|---|---|
| `collection` | string | yes | at least 1 characters; at most 80 characters |
| `filter` | object or null | no | Exact matches on document metadata |
| `k` | integer | no | at least 1.0; at most 50.0; default `5` |
| `query` | string | yes | at least 1 characters; at most 2000 characters |

### RetrieveResponse

Answer of ``POST /v1/retrieve``: the best chunks first.

| Field | Type | Required | Notes |
|---|---|---|---|
| `collection` | string | yes |  |
| `data` | array of [RetrievedChunk](#retrievedchunk) | yes |  |
| `object` | `"list"` | no | default `"list"` |

### RetrievedChunk

| Field | Type | Required | Notes |
|---|---|---|---|
| `chunk_id` | string | yes |  |
| `content` | string | yes |  |
| `document_id` | string | yes |  |
| `score` | number | yes |  |
| `source` | string or null | yes | Where the document came from, when it was added from one |
| `title` | string | yes |  |

### RoleIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `role` | string | yes |  |

### RoleOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `role` | string | yes |  |
| `sub` | string | yes |  |

### SearchHit

| Field | Type | Required | Notes |
|---|---|---|---|
| `chunk_id` | string | yes |  |
| `content` | string | yes |  |
| `document_id` | string | yes |  |
| `score` | number | yes |  |
| `source` | string or null | yes | Where the document came from, when it was added from one |
| `title` | string | yes |  |

### SearchIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `collection` | string | yes |  |
| `filter` | object or null | no |  |
| `k` | integer | no | at least 1.0; at most 50.0; default `10` |
| `query` | string | yes | at least 1 characters; at most 2000 characters |

### SearchOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `results` | array of [SearchHit](#searchhit) | yes |  |

### SecretOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `secret` | string | yes | New signing secret; the old one also signs for 24 hours |

### SeriesBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `description` | string | no | at most 2000 characters; default `""` |
| `slug` | string | yes | at least 1 characters; at most 100 characters |
| `title` | string | yes | at least 1 characters; at most 300 characters |

### SeriesItemsBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `item_ids` | array of string (uuid) | yes | every story, in order; at most 200 items |

### SeriesOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `description` | string | yes |  |
| `id` | string | yes |  |
| `slug` | string | yes |  |
| `stories` | integer | yes |  |
| `title` | string | yes |  |

### Source

A retrieved passage the model was given; its ``index`` is the number the model cites.

| Field | Type | Required | Notes |
|---|---|---|---|
| `chunk_id` | string | yes |  |
| `document_id` | string | yes |  |
| `index` | integer | yes | The source's number, as the model was asked to cite it: [1] |
| `score` | number | yes |  |
| `source` | string or null | yes |  |
| `title` | string | yes |  |

### SourceIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `collection` | string | yes |  |
| `exclude` | array of string | no | default `[]` |
| `include` | array of string | no | default `[]` |
| `max_depth` | integer | no | at least 0.0; at most 10.0; default `2` |
| `max_pages` | integer | no | at least 1.0; at most 10000.0; default `500` |
| `refresh_hours` | integer | no | at least 1.0; default `168` |
| `render` | string | no | default `"never"` |
| `seed_url` | string | yes | at most 2000 characters |
| `sitemap_url` | string or null | no | at most 2000 characters |

### SourceOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `collection_id` | string | yes |  |
| `created_at` | string (date-time) | yes |  |
| `exclude` | array of string | yes |  |
| `id` | string | yes |  |
| `include` | array of string | yes |  |
| `last_run_at` | string (date-time) or null | yes |  |
| `max_depth` | integer | yes |  |
| `max_pages` | integer | yes |  |
| `refresh_hours` | integer | yes |  |
| `render` | string | yes |  |
| `seed_url` | string | yes |  |
| `sitemap_url` | string or null | yes |  |
| `status` | string | yes |  |

### SourcePatch

| Field | Type | Required | Notes |
|---|---|---|---|
| `status` | string | yes |  |

### SourceSummary

| Field | Type | Required | Notes |
|---|---|---|---|
| `by_change` | object of integer | yes |  |
| `changed_since` | integer or null | yes |  |
| `last_plan` | object or null | yes |  |
| `pages` | integer | yes |  |

### SsoConnectionIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `client_secret` | string or null | no | OIDC client secret. Sent to the user pool, never stored or returned.; at most 1024 characters |
| `default_role` | string | no | member or admin: the role people join with; default `"member"` |
| `protocol` | string | yes | saml or oidc |
| `settings` | object of string | yes | SAML: metadata_url, or metadata_xml (the metadata file's XML). OIDC: issuer and client_id. All addresses https://. |

### SsoConnectionOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `default_role` | string | yes |  |
| `enabled` | boolean | yes |  |
| `protocol` | string | yes |  |
| `provider` | string | yes | The identity provider's name at sign-in |
| `required` | boolean | yes |  |
| `settings` | object of string | yes |  |

### SsoDomainIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `domain` | string | yes | at least 4 characters; at most 253 characters |

### SsoDomainOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `domain` | string | yes |  |
| `record_name` | string | yes | Where to add the TXT record |
| `record_value` | string | yes | The TXT record's value |
| `verified_at` | string (date-time) or null | yes |  |

### SsoRouteOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `provider` | string or null | yes |  |
| `required` | boolean | yes |  |

### SsoSwitchesIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `enabled` | boolean or null | no |  |
| `required` | boolean or null | no | People on the verified domains must sign in through this connection |

### StaleDocument

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `url` | string | yes |  |
| `version` | string | yes |  |

### StatementLine

| Field | Type | Required | Notes |
|---|---|---|---|
| `credits` | integer | yes |  |
| `errors` | integer | yes |  |
| `kind` | string | yes |  |
| `model` | string | yes |  |
| `requests` | integer | yes |  |
| `tokens_in` | integer | yes |  |
| `tokens_out` | integer | yes |  |

### StoryAccess

Whether this reader gets the whole story, as the app's access check decided (a paywall).

| Field | Type | Required | Notes |
|---|---|---|---|
| `full` | boolean | yes |  |
| `reason` | string | yes | why, e.g. free_quota, entitled, gift, crawler or wall |
| `receipt` | boolean | no | a read receipt was started for this signed-in reader, so the page may send reading pings for the story's id; default `false` |
| `remaining` | integer | no | further new stories this window; -1 = unmetered; default `-1` |
| `require_account` | boolean | no | the wall is: create a free account; default `false` |
| `wall` | one of `"hard"`, `"soft"` or null | no |  |

### StreakOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `best` | integer | yes |  |
| `current` | integer | yes | consecutive weeks that met the goal |
| `goal` | integer | yes |  |
| `met_this_week` | boolean | yes |  |
| `progress` | integer | yes | items finished so far this week |
| `week` | string | yes | this ISO week in the organization's time zone, e.g. 2026-W41 |

### SubmissionRef

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `status` | string | yes |  |

### SubmitBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `body` | string | yes | at least 1 characters; at most 5000 characters |
| `org_id` | string | yes |  |
| `side` | string | yes | at least 1 characters; at most 40 characters |

### SuspendIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `reason` | string | no | at most 300 characters; default `""` |

### TemplateBlockOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `label` | string | yes |  |
| `max` | integer or null | yes |  |
| `placeholder` | object | yes |  |
| `required` | boolean | yes |  |
| `type` | string | yes |  |

### TemplateOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `blocks` | array of [TemplateBlockOut](#templateblockout) | yes |  |
| `type` | string | yes | The story type this template is for |

### TextBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | yes | at least 1 characters; at most 5000 characters |

### TextChange

| Field | Type | Required | Notes |
|---|---|---|---|
| `new` | string | yes |  |
| `old` | string | yes |  |

### TopicCount

| Field | Type | Required | Notes |
|---|---|---|---|
| `count` | integer | yes |  |
| `topic` | string | yes |  |

### TopicsBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `topics` | array of string | yes | at most 50 items |

### TransferIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `confirm` | string | yes | the organization's slug |
| `to` | string | yes | sub of the member who becomes owner |

### TranslatedOut

A machine-translated draft: the variant, its new version and any glossary terms missed.

| Field | Type | Required | Notes |
|---|---|---|---|
| `missing_terms` | array of string | yes |  |
| `variant` | [VariantOut](#variantout) | yes |  |
| `version_id` | string | yes |  |

### TypeUse

| Field | Type | Required | Notes |
|---|---|---|---|
| `bytes` | integer | yes |  |
| `content_type` | string | yes |  |
| `files` | integer | yes |  |

### UnlockOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `credits` | integer | yes | the reader's credits left with this organization |
| `newly_unlocked` | boolean | yes | false when the item was already unlocked |
| `unlocked` | boolean | yes |  |

### UploadDone

| Field | Type | Required | Notes |
|---|---|---|---|
| `file_id` | string | yes |  |
| `size` | integer | yes |  |
| `status` | string | yes |  |

### UploadIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `content_type` | string | yes | at least 3 characters; at most 100 characters |
| `filename` | string | yes | at least 1 characters; at most 255 characters |
| `size` | integer | yes | more than 0.0 |

### UploadTicket

| Field | Type | Required | Notes |
|---|---|---|---|
| `file_id` | string | yes |  |
| `upload` | [PresignedPost](#presignedpost) | yes |  |

### Usage

``prompt_tokens`` counts every input token, cached or not (the OpenAI convention); the two
cache fields say how many of them were written to or read from the provider's prompt cache.

| Field | Type | Required | Notes |
|---|---|---|---|
| `cache_read_tokens` | integer | no | default `0` |
| `cache_write_tokens` | integer | no | default `0` |
| `completion_tokens` | integer | no | default `0` |
| `prompt_tokens` | integer | no | default `0` |
| `total_tokens` | integer | no | default `0` |

### UsageStatement

| Field | Type | Required | Notes |
|---|---|---|---|
| `budget_credits` | integer or null | yes |  |
| `credits` | integer | yes |  |
| `errors` | integer | yes |  |
| `from` | string | yes |  |
| `lines` | array of [StatementLine](#statementline) | yes |  |
| `org_id` | string | yes |  |
| `percent_of_budget` | number or null | yes |  |
| `period` | string | yes |  |
| `requests` | integer | yes |  |
| `to` | string | yes | The first day after the month |
| `tokens_in` | integer | yes |  |
| `tokens_out` | integer | yes |  |

### UsageSummary

| Field | Type | Required | Notes |
|---|---|---|---|
| `blocked` | integer | no | default `0` |
| `by_day` | array of [DayUsage](#dayusage) | yes |  |
| `by_kind` | array of [KindUsage](#kindusage) | no | default `[]` |
| `by_model` | array of [ModelUsage](#modelusage) | yes |  |
| `credits` | integer | yes |  |
| `days` | integer | yes |  |
| `errors` | integer | no | default `0` |
| `requests` | integer | yes |  |
| `tokens_in` | integer | yes |  |
| `tokens_out` | integer | yes |  |

### ValidationError

| Field | Type | Required | Notes |
|---|---|---|---|
| `ctx` | object | no |  |
| `input` | any | no |  |
| `loc` | array of string or integer | yes |  |
| `msg` | string | yes |  |
| `type` | string | yes |  |

### VariantOut

The latest version of an item in one language: ``draft``, ``ready`` or ``published``.

| Field | Type | Required | Notes |
|---|---|---|---|
| `lang` | string | yes |  |
| `state` | one of `"draft"`, `"ready"`, `"published"` | yes |  |
| `version_id` | string | yes |  |

### VersionBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `author_kind` | string | no | default `"human"` |
| `body` | array of object | yes |  |
| `change_note` | string | no | default `""` |
| `disclosures` | array of object | no | default `[]` |
| `lang` | string | yes |  |
| `summary` | string | no | default `""` |
| `title` | string | yes |  |

### VersionDiff

What changed from one version of an item to another. Unchanged blocks are left out.

| Field | Type | Required | Notes |
|---|---|---|---|
| `changes` | array of [BlockChange](#blockchange) | yes |  |
| `from_version` | [VersionSummary](#versionsummary) | yes |  |
| `summary` | [TextChange](#textchange) or null | yes |  |
| `title` | [TextChange](#textchange) or null | yes |  |
| `to_version` | [VersionSummary](#versionsummary) | yes |  |

### VersionOut

One version with its full content.

| Field | Type | Required | Notes |
|---|---|---|---|
| `author_kind` | string | yes |  |
| `body` | array of object | yes |  |
| `change_note` | string | yes |  |
| `created_at` | string (date-time) | yes |  |
| `created_by` | string or null | yes |  |
| `disclosures` | array of object | yes |  |
| `id` | string | yes |  |
| `lang` | string | yes |  |
| `number` | integer | yes |  |
| `summary` | string | yes |  |
| `title` | string | yes |  |

### VersionRef

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes |  |
| `number` | integer | yes |  |

### VersionSummary

| Field | Type | Required | Notes |
|---|---|---|---|
| `author_kind` | string | yes |  |
| `id` | string | yes |  |
| `lang` | string | yes |  |
| `number` | integer | yes |  |
| `title` | string | yes |  |

### WebhookOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `duplicates` | integer | yes |  |
| `processed` | integer | yes |  |

### WindowBody

A restricted-mode window: while it runs, items of ``block_types`` cannot publish and every
item needs each attestation in ``require_check`` recorded in ``attrs["attested"]``.

| Field | Type | Required | Notes |
|---|---|---|---|
| `block_types` | array of string | no | at most 20 items; default `[]` |
| `ends_at` | string (date-time) | yes |  |
| `name` | string | yes | at least 1 characters; at most 100 characters |
| `region` | string or null | no | at least 1 characters; at most 35 characters |
| `require_check` | array of string | no | at most 20 items; default `[]` |
| `starts_at` | string (date-time) | yes |  |

### WindowOut

| Field | Type | Required | Notes |
|---|---|---|---|
| `block_types` | array of string | yes |  |
| `ends_at` | string (date-time) | yes |  |
| `name` | string | yes |  |
| `region` | string or null | yes |  |
| `require_check` | array of string | yes |  |
| `running` | boolean | yes |  |
| `starts_at` | string (date-time) | yes |  |

### tsp__accounts__api__ProfileIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | at least 1 characters; at most 120 characters |

### tsp__cms__api__ReviewBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `decision` | one of `"living"`, `"frozen"` | yes |  |
| `reason` | string | no | default `""` |

### tsp__cms__api__ScheduleBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | string (date-time) | yes |  |
| `internal_note` | string | no | default `""` |
| `kind` | string or null | no |  |
| `public_note` | string or null | no |  |

### tsp__engage__api__ReviewBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `accept` | boolean | yes |  |
| `note` | string | no | at most 1000 characters; default `""` |

### tsp__engage__api__ScheduleBody

| Field | Type | Required | Notes |
|---|---|---|---|
| `closes_at` | string (date-time) or null | no |  |
| `opens_at` | string (date-time) or null | no |  |

### tsp__payments__api__ProfileIn

| Field | Type | Required | Notes |
|---|---|---|---|
| `address` | string | yes | at least 5 characters; at most 500 characters |
| `city` | string or null | no | Needed for GST e-invoices; at most 50 characters |
| `country` | string | no | at least 2 characters; at most 2 characters; default `"IN"` |
| `email` | string | yes | at least 3 characters; at most 200 characters |
| `gstin` | string or null | no |  |
| `legal_name` | string | yes | at least 2 characters; at most 200 characters |
| `pincode` | string or null | no | PIN or postal code; six digits in India; at most 12 characters |
| `state_code` | string or null | no |  |
