"""CloudFront in front of an S3 frontend bucket and the API origin."""

from __future__ import annotations

import aws_cdk as cdk
import aws_cdk.aws_certificatemanager as acm
import aws_cdk.aws_cloudfront as cloudfront
import aws_cdk.aws_cloudfront_origins as origins
import aws_cdk.aws_s3 as s3
from constructs import Construct

from .config import EnvConfig

_PRICE_CLASS = {
    "100": cloudfront.PriceClass.PRICE_CLASS_100,
    "200": cloudfront.PriceClass.PRICE_CLASS_200,
    "All": cloudfront.PriceClass.PRICE_CLASS_ALL,
}

# Static pages live at /<name>/index.html (Astro `format: directory`), so /pricing is rewritten to
# /pricing/index.html. The single-page web app under /app falls back to /app/index.html for client-side
# routes. /api is never rewritten. (S3 answers a missing key with an XML error: a friendly 404 page would
# need a CloudFront custom error response, which would also mask real 403/404 answers from the API.)
_SPA_REWRITE = """
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (uri.indexOf('/api/') === 0 || uri.indexOf('.') !== -1) { return request; }
  if (uri === '/app' || uri.indexOf('/app/') === 0) { request.uri = '/app/index.html'; return request; }
  request.uri = uri.replace(/\/$/, '') + '/index.html';
  return request;
}
""".strip()


# Applied to the site (not /api): the console and API pages have their own needs. Razorpay Checkout,
# Cloudflare Turnstile and hCaptcha are allowed because the kit's pages use them; remove what you do not.
DEFAULT_CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' https://checkout.razorpay.com https://challenges.cloudflare.com https://js.hcaptcha.com",
        "frame-src https://api.razorpay.com https://checkout.razorpay.com https://challenges.cloudflare.com https://newassets.hcaptcha.com",
        "connect-src 'self' https://api.razorpay.com https://lumberjack.razorpay.com",
        "img-src 'self' data: https:",
        "style-src 'self' 'unsafe-inline'",
        "font-src 'self' data:",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "object-src 'none'",
    ]
)


def frontend_bucket_name(env: EnvConfig) -> str:
    return f"{env.prefix}-frontend-{env.account}"


class Site(Construct):
    def __init__(
        self, scope: Construct, id: str, *, env: EnvConfig, api_origin_domain: str
    ) -> None:
        super().__init__(scope, id)
        cfg = env.compute

        self.bucket = s3.Bucket(
            self,
            "Frontend",
            bucket_name=frontend_bucket_name(env),
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )

        # DNS stays at the registrar: the stack pauses here until you add the validation CNAME.
        self.certificate = acm.Certificate(
            self,
            "Cert",
            domain_name=env.domain.app,
            validation=acm.CertificateValidation.from_dns(),
        )

        spa_rewrite = cloudfront.Function(
            self,
            "SpaRewrite",
            code=cloudfront.FunctionCode.from_inline(_SPA_REWRITE),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
        )

        api_origin = origins.HttpOrigin(
            api_origin_domain,
            protocol_policy=cloudfront.OriginProtocolPolicy.HTTP_ONLY,
            http_port=cfg.container_port,
            custom_headers={"X-Origin-Verify": env.origin_verify_secret},
            read_timeout=cdk.Duration.seconds(60),  # streaming LLM replies need headroom
        )

        headers = cloudfront.ResponseHeadersPolicy(
            self,
            "Headers",
            security_headers_behavior=cloudfront.ResponseSecurityHeadersBehavior(
                content_security_policy=cloudfront.ResponseHeadersContentSecurityPolicy(
                    content_security_policy=env.edge.csp or DEFAULT_CSP, override=True
                ),
                content_type_options=cloudfront.ResponseHeadersContentTypeOptions(override=True),
                frame_options=cloudfront.ResponseHeadersFrameOptions(
                    frame_option=cloudfront.HeadersFrameOption.DENY, override=True
                ),
                referrer_policy=cloudfront.ResponseHeadersReferrerPolicy(
                    referrer_policy=cloudfront.HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN,
                    override=True,
                ),
                strict_transport_security=cloudfront.ResponseHeadersStrictTransportSecurity(
                    access_control_max_age=cdk.Duration.days(365),
                    include_subdomains=True,
                    override=True,
                ),
            ),
            custom_headers_behavior=cloudfront.ResponseCustomHeadersBehavior(
                custom_headers=[
                    cloudfront.ResponseCustomHeader(
                        header="Permissions-Policy",
                        value="camera=(), microphone=(), geolocation=(), payment=(self)",
                        override=True,
                    )
                ]
            ),
        )
        self.distribution = cloudfront.Distribution(
            self,
            "Cdn",
            domain_names=[env.domain.app],
            certificate=self.certificate,
            default_root_object="index.html",
            price_class=_PRICE_CLASS[env.cloudfront_price_class],
            web_acl_id=env.cloudfront_web_acl_arn or None,
            http_version=cloudfront.HttpVersion.HTTP2_AND_3,
            minimum_protocol_version=cloudfront.SecurityPolicyProtocol.TLS_V1_2_2021,
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(self.bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
                response_headers_policy=headers,
                function_associations=[
                    cloudfront.FunctionAssociation(
                        function=spa_rewrite, event_type=cloudfront.FunctionEventType.VIEWER_REQUEST
                    )
                ],
            ),
            additional_behaviors={
                "/api/*": cloudfront.BehaviorOptions(
                    origin=api_origin,
                    viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
                    allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                    cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,
                    origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
                )
            },
        )

        # Output keys are pinned: inside a construct CDK would add a hash (SiteDistributionId1A2B3C4D),
        # and the deploy workflow reads DistributionId by name.
        for key, value in (
            ("DistributionDomain", self.distribution.distribution_domain_name),
            ("DistributionId", self.distribution.distribution_id),
            ("CertificateArn", self.certificate.certificate_arn),
        ):
            cdk.CfnOutput(self, key, value=value).override_logical_id(key)
