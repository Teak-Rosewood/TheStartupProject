"""Distribution: newsletters, share cards, structured data, sitemaps, labelled AI illustrations."""

from .api import build_router
from .cards import card_key, get_or_render, render_card
from .images import (
    BedrockImageGenerator,
    GeneratedImage,
    ImageGenerator,
    OpenAIImageGenerator,
    Provenance,
    ai_figure,
    ai_image_labelled,
    generate_image,
    unlabelled_ai_images,
)
from .items import Item, Variant
from .newsletter import (
    Recipient,
    digest_context,
    in_segment,
    items_for,
    send_digest,
    send_time,
    templates_dir,
)
from .seo import (
    NEWS_SITEMAP_URLS,
    SITEMAP_URLS,
    hreflang,
    jsonld_article,
    jsonld_script,
    news_sitemap,
    robots_txt,
    sitemap,
    sitemap_index,
    sitemap_name,
    sitemap_pages,
)
from .social import meta_html, social_copy, social_meta

__all__ = [
    "NEWS_SITEMAP_URLS",
    "SITEMAP_URLS",
    "hreflang",
    "sitemap_name",
    "sitemap_pages",
    "GeneratedImage",
    "ImageGenerator",
    "Item",
    "BedrockImageGenerator",
    "OpenAIImageGenerator",
    "Provenance",
    "Recipient",
    "Variant",
    "ai_figure",
    "ai_image_labelled",
    "build_router",
    "card_key",
    "digest_context",
    "generate_image",
    "get_or_render",
    "in_segment",
    "jsonld_article",
    "jsonld_script",
    "meta_html",
    "news_sitemap",
    "render_card",
    "robots_txt",
    "items_for",
    "send_digest",
    "send_time",
    "sitemap",
    "sitemap_index",
    "social_copy",
    "social_meta",
    "templates_dir",
    "unlabelled_ai_images",
]
