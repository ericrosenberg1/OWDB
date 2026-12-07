"""XML sitemaps for the public record types.

Each section lists one detail page per public row. Sections that carry the
review gate read through `.public()`, so a rejected row never appears.
Querysets use `.only()` so a sitemap page loads the URL fields and the
`updated_at` stamp, never a full row, and `location()` builds the path from
those fields with no extra query. Django paginates each section at `limit`.
"""

from django.contrib.sitemaps import Sitemap
from django.urls import reverse

from owdb_django.owdbapp.models import (
    Book,
    Event,
    Match,
    Podcast,
    PodcastEpisode,
    Promotion,
    Special,
    Stable,
    Title,
    TVShow,
    Venue,
    VideoGame,
    Wrestler,
)

SITEMAP_LIMIT = 10000


class RecordSitemap(Sitemap):
    """Base for a model with a unique slug and a `updated_at` stamp."""

    protocol = "https"
    limit = SITEMAP_LIMIT
    model = None
    url_name = ""
    gated = False
    changefreq = "weekly"

    def items(self):
        qs = self.model.objects.all()
        if self.gated:
            qs = qs.public()
        return qs.exclude(slug="").only("pk", "slug", "updated_at").order_by("pk")

    def lastmod(self, obj):
        return obj.updated_at

    def location(self, obj):
        # An all-digit slug ("9000") resolves to the <int:pk> route, which
        # would serve whatever row has that pk, or 404 (ROS-5106). List the
        # pk URL for those rows; the view serves it without a redirect.
        if obj.slug.isdigit():
            return reverse(self.url_name.removesuffix("_slug"), args=[obj.pk])
        return reverse(self.url_name, args=[obj.slug])


class WrestlerSitemap(RecordSitemap):
    model = Wrestler
    url_name = "wrestler_detail_slug"
    gated = True


class PromotionSitemap(RecordSitemap):
    model = Promotion
    url_name = "promotion_detail_slug"
    gated = True


class EventSitemap(RecordSitemap):
    model = Event
    url_name = "event_detail_slug"
    gated = True


class TitleSitemap(RecordSitemap):
    model = Title
    url_name = "title_detail_slug"
    gated = True


class VenueSitemap(RecordSitemap):
    model = Venue
    url_name = "venue_detail_slug"
    gated = True


class StableSitemap(RecordSitemap):
    model = Stable
    url_name = "stable_detail_slug"
    gated = True


class TVShowSitemap(RecordSitemap):
    model = TVShow
    url_name = "tv_show_detail_slug"
    gated = True


class VideoGameSitemap(RecordSitemap):
    model = VideoGame
    url_name = "game_detail_slug"


class PodcastSitemap(RecordSitemap):
    model = Podcast
    url_name = "podcast_detail_slug"


class BookSitemap(RecordSitemap):
    model = Book
    url_name = "book_detail_slug"


class SpecialSitemap(RecordSitemap):
    model = Special
    url_name = "special_detail_slug"


class MatchSitemap(RecordSitemap):
    """Matches have no slug, so the URL uses the primary key."""

    model = Match
    url_name = "match_detail"

    def items(self):
        return Match.objects.public().only("pk", "updated_at").order_by("pk")

    def location(self, obj):
        return reverse(self.url_name, args=[obj.pk])


class PodcastEpisodeSitemap(MatchSitemap):
    """Episode slugs are not unique, so the URL uses the primary key."""

    model = PodcastEpisode
    url_name = "episode_detail"

    def items(self):
        return PodcastEpisode.objects.only("pk", "updated_at").order_by("pk")


class StaticSitemap(Sitemap):
    """Home, About, Privacy, and the section list pages (no query strings)."""

    protocol = "https"
    changefreq = "daily"
    priority = 0.8
    url_names = [
        "index",
        "about",
        "privacy",
        "wrestlers",
        "promotions",
        "events",
        "matches",
        "titles",
        "venues",
        "stables",
        "tv_shows",
        "games",
        "podcasts",
        "books",
        "specials",
        "hot100",
        "hot100_history",
        "top_matches",
    ]

    def items(self):
        return self.url_names

    def location(self, item):
        return reverse(item)


SITEMAPS = {
    "static": StaticSitemap,
    "wrestlers": WrestlerSitemap,
    "promotions": PromotionSitemap,
    "events": EventSitemap,
    "matches": MatchSitemap,
    "titles": TitleSitemap,
    "venues": VenueSitemap,
    "stables": StableSitemap,
    "tv-shows": TVShowSitemap,
    "games": VideoGameSitemap,
    "podcasts": PodcastSitemap,
    "episodes": PodcastEpisodeSitemap,
    "books": BookSitemap,
    "specials": SpecialSitemap,
}
