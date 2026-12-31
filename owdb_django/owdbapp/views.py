from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django.contrib import admin, messages
from django.contrib.auth.models import User
from django.views.generic import ListView, DetailView, TemplateView
from django.http import HttpResponse, HttpResponsePermanentRedirect
from django.urls import reverse
from django.db.models import Count, Q
from django.core.mail import send_mail
from django.conf import settings
from django.utils import timezone
from django.core.cache import cache
from django import forms
from datetime import timedelta
import logging

from owdb_django.client_ip import get_client_ip

from .models import (
    Wrestler,
    Promotion,
    Event,
    Match,
    Title,
    Venue,
    Stable,
    VideoGame,
    Podcast,
    PodcastEpisode,
    Book,
    Special,
    TVShow,
    ActionFigure,
    ThemeSong,
    TrainingSchool,
    UserRating,
    APIKey,
    UserProfile,
    EmailVerificationToken,
    Hot100Ranking,
)

logger = logging.getLogger(__name__)


# =============================================================================
# Custom Forms
# =============================================================================


class SignupForm(forms.Form):
    """Custom signup form with email requirement."""

    username = forms.CharField(
        max_length=150,
        min_length=3,
        help_text="Required. 3-150 characters. Letters, digits and @/./+/-/_ only.",
    )
    email = forms.EmailField(help_text="Required. A valid email address for verification.")
    password1 = forms.CharField(
        label="Password",
        widget=forms.PasswordInput,
        min_length=8,
        help_text="At least 8 characters.",
    )
    password2 = forms.CharField(
        label="Confirm Password",
        widget=forms.PasswordInput,
        help_text="Enter the same password again.",
    )

    def clean_username(self):
        username = self.cleaned_data.get("username")
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("This username is already taken.")
        return username

    def clean_email(self):
        email = self.cleaned_data.get("email")
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("This email is already registered.")
        return email

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            raise forms.ValidationError("Passwords do not match.")
        return cleaned_data


class PaginatedListView(ListView):
    """Base class for paginated list views with search support."""

    paginate_by = 25
    search_fields = []

    def get_paginate_by(self, queryset):
        """Allow per_page parameter to override default pagination."""
        per_page = self.request.GET.get("per_page")
        if per_page and per_page.isdigit() and int(per_page) in [25, 50, 100]:
            return int(per_page)
        return self.paginate_by

    def get_queryset(self):
        queryset = super().get_queryset()
        query = self.request.GET.get("q", "").strip()
        # Security: Limit query length to prevent abuse
        if query and len(query) > 200:
            query = query[:200]
        if query and self.search_fields:
            q_objects = Q()
            for field in self.search_fields:
                q_objects |= Q(**{f"{field}__icontains": query})
            queryset = queryset.filter(q_objects)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["search_placeholder"] = getattr(
            self, "search_placeholder", self.model.__name__.lower() + "s"
        )
        return context

    def is_empty_unfiltered(self, context):
        """True when the list has no records and no search or filter applies."""
        if self.request.GET.keys() - {"page", "per_page"}:
            return False
        return not context["object_list"]

    def render_to_response(self, context, **response_kwargs):
        response = super().render_to_response(context, **response_kwargs)
        if self.is_empty_unfiltered(context):
            # A list with no records is a soft 404 to Google. Keep it out of
            # the index and let crawlers follow the links on the page.
            response["X-Robots-Tag"] = "noindex, follow"
        return response


# =============================================================================
# Homepage
# =============================================================================


class IndexView(TemplateView):
    template_name = "index.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Home"

        # Always compute stats fresh - caching was causing stale data issues
        # Database counts are fast enough and accurate data is more important
        # Gated models count through .public() so the totals match what the
        # list pages can show: a rejected row is not an entry in the database
        # as far as a visitor is concerned.
        stats = {
            "wrestlers": Wrestler.objects.public().count(),
            "promotions": Promotion.objects.public().count(),
            "events": Event.objects.public().count(),
            "matches": Match.objects.public().count(),
            "titles": Title.objects.public().count(),
            "venues": Venue.objects.public().count(),
            "stables": Stable.objects.public().count(),
            "video_games": VideoGame.objects.count(),
            "podcasts": Podcast.objects.count(),
            "books": Book.objects.count(),
            "specials": Special.objects.count(),
        }
        stats["total"] = sum(stats.values())
        context["stats"] = stats

        # Honest counts: `stats` above is every non-rejected row regardless
        # of review state, so a database that's 90% unverified `candidate`
        # rows reads as a wall of green numbers. verified_stats is the same categories,
        # counted with the review gate applied. Wrestlers/Promotions/Events/
        # Matches/Titles/Venues/Stables carry the four-state
        # `verification_state` (VerificationMixin); Video Games/Podcasts/
        # Books/Specials predate that and only have a plain `verified`
        # boolean, so they're counted on that flag instead — same honest
        # intent, simpler mechanism.
        verified_stats = {
            "wrestlers": Wrestler.objects.filter(verification_state="verified").count(),
            "promotions": Promotion.objects.filter(verification_state="verified").count(),
            "events": Event.objects.filter(verification_state="verified").count(),
            "matches": Match.objects.filter(verification_state="verified").count(),
            "titles": Title.objects.filter(verification_state="verified").count(),
            "venues": Venue.objects.filter(verification_state="verified").count(),
            "stables": Stable.objects.filter(verification_state="verified").count(),
            "video_games": VideoGame.objects.filter(verified=True).count(),
            "podcasts": Podcast.objects.filter(verified=True).count(),
            "books": Book.objects.filter(verified=True).count(),
            "specials": Special.objects.filter(verified=True).count(),
        }
        verified_stats["total"] = sum(verified_stats.values())
        context["verified_stats"] = verified_stats

        # Get latest additions (wrestlers, promotions, titles)
        context["latest_wrestlers"] = Wrestler.objects.public().order_by("-created_at")[:10]
        context["latest_promotions"] = Promotion.objects.public().order_by("-created_at")[:10]
        context["latest_titles"] = (
            Title.objects.public().select_related("promotion").order_by("-created_at")[:10]
        )

        # Get recent and upcoming events
        from datetime import date

        today = date.today()

        # Recent events (past events, newest first)
        context["recent_events"] = (
            Event.objects.public()
            .select_related("promotion")
            .filter(date__lte=today)
            .order_by("-date")[:10]
        )

        # Upcoming events (future events, soonest first)
        context["upcoming_events"] = (
            Event.objects.public()
            .select_related("promotion")
            .filter(date__gt=today)
            .order_by("date")[:10]
        )

        # Promotion-specific events (past only)
        context["wwe_events"] = (
            Event.objects.public()
            .select_related("promotion")
            .filter(promotion__name__icontains="WWE", date__lte=today)
            .order_by("-date")[:10]
        )
        context["aew_events"] = (
            Event.objects.public()
            .select_related("promotion")
            .filter(promotion__name__icontains="AEW", date__lte=today)
            .order_by("-date")[:10]
        )

        # Get Hot 100 for homepage
        hot100_ranking = Hot100Ranking.get_current()
        if hot100_ranking:
            context["hot100_entries"] = hot100_ranking.entries.select_related("wrestler").all()[:10]
        else:
            context["hot100_entries"] = []

        return context


# =============================================================================
# About Page
# =============================================================================


class AboutView(TemplateView):
    template_name = "about.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "About OWDB"
        context["stats"] = {
            "wrestlers": Wrestler.objects.public().count(),
            "promotions": Promotion.objects.public().count(),
            "events": Event.objects.public().count(),
            "matches": Match.objects.public().count(),
            "titles": Title.objects.public().count(),
            "venues": Venue.objects.public().count(),
            "stables": Stable.objects.public().count(),
            "games": VideoGame.objects.count(),
            "books": Book.objects.count(),
            "podcasts": Podcast.objects.count(),
            "specials": Special.objects.count(),
        }
        return context


# =============================================================================
# Privacy Policy
# =============================================================================


class PrivacyView(TemplateView):
    template_name = "privacy.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Privacy Policy"
        return context


# =============================================================================
# Wrestler Views
# =============================================================================


class WrestlerListView(PaginatedListView):
    model = Wrestler
    template_name = "wrestlers.html"
    context_object_name = "wrestlers"
    search_fields = ["name", "real_name", "aliases", "hometown", "nationality"]
    search_placeholder = "wrestlers by name, alias, hometown..."

    def get_queryset(self):
        # Review gate: rejected wrestlers never reach a public list. See
        # VerificationQuerySet.public() in models.py.
        return super().get_queryset().public()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Wrestlers"
        return context


class CanonicalSlugMixin:
    """Serve each object at one URL (ROS-5103).

    Every slugged entity answers at both /<type>/<pk>/ and /<type>/<slug>/ with
    a 200, and Google files one of them as "Duplicate without user-selected
    canonical". A pk request now 301s to the slug URL. Numeric slugs are left
    alone: "/venues/9000/" resolves to the <int:pk> route, so redirecting to it
    would loop or 404.
    """

    slug_url_name = None

    def get(self, request, *args, **kwargs):
        if self.slug_url_name and "pk" in kwargs:
            obj = self.get_object()
            slug = getattr(obj, "slug", None)
            if slug and not str(slug).isdigit():
                target = reverse(self.slug_url_name, args=[slug])
                qs = request.META.get("QUERY_STRING")
                return HttpResponsePermanentRedirect(f"{target}?{qs}" if qs else target)
        return super().get(request, *args, **kwargs)


class WrestlerDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "wrestler_detail_slug"
    model = Wrestler
    template_name = "wrestler_detail.html"
    context_object_name = "wrestler"

    def get_queryset(self):
        # Review gate: a rejected wrestler's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py.
        return super().get_queryset().public()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        wrestler = self.object
        context["page_title"] = wrestler.name

        # Recent matches with per-match W/L badge precomputed for the
        # template (avoids one query per row in a templatetag).
        recent_matches = list(
            wrestler.matches.public()
            .select_related("event", "event__promotion", "event__venue", "winner", "title")
            .prefetch_related("wrestlers")
            .order_by("-event__date", "-match_order")[:30]
        )
        for m in recent_matches:
            m.this_result = m.result_for_wrestler(wrestler.id)
            m.opponents = [w for w in m.wrestlers.all() if w.id != wrestler.id]
        context["matches"] = recent_matches

        # Interlinking: promotions, titles, rivals, record
        context["promotions"] = wrestler.get_promotions()[:10]
        context["promotion_history"] = wrestler.get_promotion_history_with_years()
        context["titles_won"] = wrestler.get_titles_won()
        context["title_history"] = wrestler.get_title_history()
        context["rivals"] = wrestler.get_rivals(limit=10)
        context["record"] = wrestler.get_win_loss_record()

        # New ESPN-feel additions.
        context["recent_form"] = wrestler.get_recent_form(limit=10)
        context["head_to_head"] = wrestler.get_head_to_head(limit=8)

        # Extended meta categories
        context["stables"] = wrestler.get_stables()
        context["podcast_appearances"] = wrestler.get_podcast_appearances()[:10]
        context["books"] = wrestler.get_books()
        context["video_games"] = wrestler.get_video_games()
        context["specials"] = wrestler.get_specials()
        context["meta_counts"] = wrestler.get_all_meta_categories()

        # Events breakdown
        context["recent_events"] = wrestler.get_events(limit=10)

        return context


# =============================================================================
# Promotion Views
# =============================================================================


class PromotionListView(PaginatedListView):
    model = Promotion
    template_name = "promotions.html"
    context_object_name = "promotions"
    search_fields = ["name", "abbreviation", "nicknames"]
    search_placeholder = "promotions by name or abbreviation..."

    def get_queryset(self):
        # Review gate: rejected promotions never reach a public list. See
        # VerificationQuerySet.public() in models.py.
        return super().get_queryset().public()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Promotions"
        return context


class PromotionDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "promotion_detail_slug"
    model = Promotion
    template_name = "promotion_detail.html"
    context_object_name = "promotion"

    def get_queryset(self):
        # Review gate: a rejected promotion's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py. This is
        # the one entity type production currently has a live rejected row
        # for, so this is the concrete case the whole feature exists for.
        return super().get_queryset().public()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        promotion = self.object
        context["page_title"] = promotion.name
        # Events and titles are gated rows, so the related managers' .public()
        # keeps a rejected one off the promotion's page.
        context["events"] = promotion.events.public().select_related("venue").order_by("-date")[:20]
        context["titles"] = promotion.titles.public()
        # TV shows are gated, so the related manager's .public() keeps a
        # rejected show off the promotion's page.
        context["tv_shows"] = promotion.tv_shows.public().order_by("name")

        # Interlinking: wrestlers roster, venues, event timeline, stats
        context["all_wrestlers"] = promotion.get_all_wrestlers(limit=30)
        context["venues"] = promotion.get_venues(limit=10)
        context["timeline"] = promotion.get_event_timeline()
        context["stats"] = promotion.get_stats()

        return context


# =============================================================================
# Event Views
# =============================================================================


class EventListView(PaginatedListView):
    model = Event
    template_name = "events.html"
    context_object_name = "events"
    search_fields = ["name", "promotion__name", "venue__name"]
    search_placeholder = "events by name, promotion, or venue..."

    def get_queryset(self):
        # .public() is the review gate (see VerificationQuerySet in
        # models.py) — excludes rejected events from the public list.
        return super().get_queryset().public().select_related("promotion", "venue")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Events"
        return context


class EventDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "event_detail_slug"
    model = Event
    template_name = "event_detail.html"
    context_object_name = "event"

    def get_queryset(self):
        # Review gate: a rejected event's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py.
        return super().get_queryset().public().select_related("promotion", "venue", "tv_show")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        event = self.object
        context["page_title"] = event.name
        context["matches"] = (
            event.matches.public()
            .prefetch_related("wrestlers")
            .select_related("winner", "title")
            .order_by("match_order")
        )

        # Interlinking: all wrestlers on card, titles defended
        context["all_wrestlers"] = event.get_all_wrestlers()
        context["titles_defended"] = event.get_titles_defended()

        return context


# =============================================================================
# Match Views
# =============================================================================


class MatchListView(PaginatedListView):
    model = Match
    template_name = "matches.html"
    context_object_name = "matches"
    search_fields = ["match_text", "event__name", "match_type"]
    search_placeholder = "matches by description, event, or type..."

    def get_queryset(self):
        # .public() is the review gate (see VerificationQuerySet in
        # models.py) — excludes rejected matches from the public list.
        return super().get_queryset().public().select_related("event", "event__promotion")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Matches"
        return context


class TopMatchesView(PaginatedListView):
    """
    Best matches of all time — Bayesian-ranked when rating data is available,
    otherwise sorted by championship/main-event importance as a fallback so
    the page is still useful before Cagematch ratings flow in.

    Filters:
        ?year=2023            Only matches whose event date is in that year.
        ?promotion=wwe        Only matches from that promotion (slug).
        ?has_rating=1         Only matches with a populated cagematch_rating.
    """

    model = Match
    template_name = "top_matches.html"
    context_object_name = "matches"
    search_fields = ["match_text", "event__name"]
    search_placeholder = "top matches by description or event..."
    paginate_by = 50

    def get_queryset(self):
        from django.db.models import Case, When, F, FloatField, Value
        from django.db.models.functions import Coalesce

        qs = (
            Match.objects.public()
            .select_related("event", "event__promotion", "event__venue", "winner", "title")
            .prefetch_related("wrestlers")
        )

        year = self.request.GET.get("year", "").strip()
        if year.isdigit():
            qs = qs.filter(event__date__year=int(year))

        promo = self.request.GET.get("promotion", "").strip()
        if promo:
            qs = qs.filter(event__promotion__slug=promo)

        if self.request.GET.get("has_rating") == "1":
            qs = qs.filter(cagematch_rating__isnull=False)

        # Search box.
        q = self.request.GET.get("q", "").strip()
        if q:
            from django.db.models import Q

            qs = qs.filter(Q(match_text__icontains=q) | Q(event__name__icontains=q))

        # Sort key: prefer Bayesian-style "rating × log(votes)" when present,
        # otherwise fall back to title_changed + recency. The annotated
        # `sort_score` is exposed in the template so it can render the source.
        from django.db.models import ExpressionWrapper

        qs = qs.annotate(
            sort_score=Coalesce(
                # When we have cagematch_rating, prefer it (scale to 0..100).
                ExpressionWrapper(F("cagematch_rating") * 10.0, output_field=FloatField()),
                # Fallback: title changes + championship matches score high.
                Case(
                    When(title_changed=True, then=Value(50.0)),
                    When(title__isnull=False, then=Value(35.0)),
                    default=Value(0.0),
                    output_field=FloatField(),
                ),
            )
        ).order_by("-sort_score", "-event__date", "-id")
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Top Matches"
        # Filter state for the template.
        context["filter_year"] = self.request.GET.get("year", "")
        context["filter_promotion"] = self.request.GET.get("promotion", "")
        context["filter_has_rating"] = self.request.GET.get("has_rating", "") == "1"
        # Are we currently using real ratings, or the importance fallback?
        context["ratings_available"] = Match.objects.filter(cagematch_rating__isnull=False).exists()
        # Promotion list for the filter dropdown.
        context["filter_promotions"] = (
            Promotion.objects.filter(events__matches__isnull=False).distinct().order_by("name")[:30]
        )
        return context


class MatchDetailView(DetailView):
    model = Match
    template_name = "match_detail.html"
    context_object_name = "match"

    def get_queryset(self):
        # Review gate: a rejected match's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py.
        return (
            super()
            .get_queryset()
            .public()
            .select_related("event", "event__promotion", "event__venue", "title", "winner")
            .prefetch_related("wrestlers")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        match = self.object
        context["page_title"] = match.match_text

        # Interlinking: participants (wrestler objects), related matches
        context["participants"] = match.get_participants()
        context["related_matches"] = match.get_related_matches(limit=5)

        return context


# =============================================================================
# Title Views
# =============================================================================


class TitleListView(PaginatedListView):
    model = Title
    template_name = "titles.html"
    context_object_name = "titles"
    search_fields = ["name", "promotion__name"]
    search_placeholder = "titles by name or promotion..."

    def get_queryset(self):
        # .public() is the review gate (see VerificationQuerySet in
        # models.py) — excludes rejected titles from the public list. This
        # matters a lot here: Title is currently 100% candidate/verified in
        # production (no title has ever been marked "verified"), so this
        # must stay a blocklist on "rejected", never an allowlist on
        # "verified" — see the policy note on VerificationQuerySet.public().
        return super().get_queryset().public().select_related("promotion")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Titles"
        return context


class TitleDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "title_detail_slug"
    model = Title
    template_name = "title_detail.html"
    context_object_name = "title"

    def get_queryset(self):
        # Review gate: a rejected title's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py.
        return super().get_queryset().public().select_related("promotion")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        title = self.object
        context["page_title"] = title.name
        context["title_matches"] = title.title_matches.public().select_related("event", "winner")[
            :20
        ]

        # Interlinking: championship history, all champions, top defenders
        context["championship_history"] = title.get_championship_history()[:20]
        context["all_champions"] = title.get_all_champions()
        context["most_defenses"] = title.get_most_defenses(limit=10)

        return context


# =============================================================================
# Venue Views
# =============================================================================


class VenueListView(PaginatedListView):
    model = Venue
    template_name = "venues.html"
    context_object_name = "venues"
    search_fields = ["name", "location"]
    search_placeholder = "venues by name or location..."

    def get_queryset(self):
        # Review gate: rejected venues never reach a public list. See
        # VerificationQuerySet.public() in models.py.
        return super().get_queryset().public()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Venues"
        return context


class VenueDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "venue_detail_slug"
    model = Venue
    template_name = "venue_detail.html"
    context_object_name = "venue"

    def get_queryset(self):
        # Review gate: a rejected venue's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py.
        return super().get_queryset().public()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        venue = self.object
        context["page_title"] = venue.name

        # Paginated events list
        from django.core.paginator import Paginator

        # Gated like the venue itself: a rejected event stays off the list
        # and out of the paginator count.
        events = venue.events.public().select_related("promotion").order_by("-date")
        paginator = Paginator(events, 25)
        page = self.request.GET.get("page", 1)
        context["events"] = paginator.get_page(page)

        # Interlinking: promotions, top wrestlers, stats
        context["promotions"] = venue.get_promotions()[:10]
        context["top_wrestlers"] = venue.get_wrestlers(limit=10)
        context["stats"] = venue.get_stats()

        return context


# =============================================================================
# Video Game Views
# =============================================================================


class VideoGameListView(PaginatedListView):
    model = VideoGame
    template_name = "games.html"
    context_object_name = "games"
    search_fields = ["name", "systems", "developer", "publisher"]
    search_placeholder = "games by name, system, developer..."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Video Games"
        return context


class VideoGameDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "game_detail_slug"
    model = VideoGame
    template_name = "game_detail.html"
    context_object_name = "game"

    def get_queryset(self):
        return super().get_queryset().prefetch_related("promotions")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.name
        return context


# =============================================================================
# Podcast Views
# =============================================================================


class PodcastListView(PaginatedListView):
    model = Podcast
    template_name = "podcasts.html"
    context_object_name = "podcasts"
    search_fields = ["name", "hosts"]
    search_placeholder = "podcasts by name or host..."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Podcasts"
        return context


class PodcastDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "podcast_detail_slug"
    model = Podcast
    template_name = "podcast_detail.html"
    context_object_name = "podcast"

    def get_queryset(self):
        return super().get_queryset().prefetch_related("related_wrestlers")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.name
        return context


# =============================================================================
# Book Views
# =============================================================================


class BookListView(PaginatedListView):
    model = Book
    template_name = "books.html"
    context_object_name = "books"
    search_fields = ["title", "author", "isbn"]
    search_placeholder = "books by title, author, or ISBN..."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Books"
        return context


class BookDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "book_detail_slug"
    model = Book
    template_name = "book_detail.html"
    context_object_name = "book"

    def get_queryset(self):
        return super().get_queryset().prefetch_related("related_wrestlers")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.title
        return context


# =============================================================================
# Special Views
# =============================================================================


class SpecialListView(PaginatedListView):
    model = Special
    template_name = "specials.html"
    context_object_name = "specials"
    search_fields = ["title", "type"]
    search_placeholder = "specials by title or type..."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Specials & Movies"
        return context


class SpecialDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "special_detail_slug"
    model = Special
    template_name = "special_detail.html"
    context_object_name = "special"

    def get_queryset(self):
        return super().get_queryset().prefetch_related("related_wrestlers")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.title
        return context


# =============================================================================
# Stable Views
# =============================================================================


class StableListView(PaginatedListView):
    model = Stable
    template_name = "stables.html"
    context_object_name = "stables"
    # "aliases" was copied from WrestlerListView, which has that field; Stable
    # does not, so every ?q= search here 500'd with FieldError (ROS-3608).
    # Stable has no alias-like column at all, so name is the whole of it —
    # which is what search_placeholder already promises.
    search_fields = ["name"]
    search_placeholder = "stables by name..."

    def get_queryset(self):
        # .public() is the review gate (see VerificationQuerySet in
        # models.py) — excludes rejected stables from the public list.
        return (
            super().get_queryset().public().select_related("promotion").prefetch_related("members")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Stables & Factions"
        return context


class StableDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "stable_detail_slug"
    model = Stable
    template_name = "stable_detail.html"
    context_object_name = "stable"

    def get_queryset(self):
        # Review gate: a rejected stable's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py.
        return (
            super().get_queryset().public().select_related("promotion").prefetch_related("members")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        stable = self.object
        context["page_title"] = stable.name
        context["members"] = stable.members.public()
        # Review gate: filter through Match.objects.public(), not the bare
        # `matches__wrestlers__in` relation. The event itself may be fine,
        # but without this an event surfaces here on the strength of a
        # single rejected match involving a member, even though that match
        # would never render anywhere else on the site.
        context["events"] = (
            Event.objects.public()
            .filter(
                matches__in=Match.objects.public().filter(wrestlers__in=stable.members.public())
            )
            .distinct()
            .select_related("promotion", "venue")
            .order_by("-date")[:20]
        )
        return context


# =============================================================================
# Podcast Episode Views
# =============================================================================


class PodcastEpisodeDetailView(DetailView):
    # No CanonicalSlugMixin: PodcastEpisode.slug is not unique (ROS-5103).
    model = PodcastEpisode
    template_name = "podcast_episode_detail.html"
    context_object_name = "episode"

    def get_queryset(self):
        return super().get_queryset().select_related("podcast").prefetch_related("guests")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.title
        context["guests"] = self.object.guests.all()
        # Get other episodes from same podcast
        context["related_episodes"] = self.object.podcast.episodes.exclude(
            pk=self.object.pk
        ).order_by("-published_date")[:10]
        return context


# =============================================================================
# TV Show Views
#
# TVShow carries VerificationMixin (the four-state review gate), so both
# views route through .public() the same way Venue and Stable do above.
# Episodes are Event rows linked through Event.tv_show (related_name
# "episodes") and are gated in their own right, so the episode list on the
# detail page is .public() too: a rejected episode never leaks through its
# show's page.
# =============================================================================


class TVShowListView(PaginatedListView):
    model = TVShow
    template_name = "tv_shows.html"
    context_object_name = "tv_shows"
    search_fields = ["name", "network", "promotion__name"]
    search_placeholder = "TV shows by name, network, or promotion..."

    def get_queryset(self):
        # Review gate: rejected shows never reach a public list. See
        # VerificationQuerySet.public() in models.py.
        return super().get_queryset().public().select_related("promotion")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "TV Shows"
        return context


class TVShowDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "tv_show_detail_slug"
    model = TVShow
    template_name = "tv_show_detail.html"
    context_object_name = "tv_show"

    def get_queryset(self):
        # Review gate: a rejected show's detail page 404s instead of
        # rendering. See VerificationQuerySet.public() in models.py.
        return super().get_queryset().public().select_related("promotion")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        tv_show = self.object
        context["page_title"] = tv_show.name

        # Paginated episode list, newest first, gated like the show itself.
        from django.core.paginator import Paginator

        episodes = tv_show.episodes.public().select_related("venue").order_by("-date")
        paginator = Paginator(episodes, 25)
        page = self.request.GET.get("page", 1)
        context["episodes"] = paginator.get_page(page)
        context["episode_count"] = paginator.count
        context["first_episode"] = tv_show.episodes.public().order_by("date").first()
        context["latest_episode"] = tv_show.get_latest_episode()

        return context


# =============================================================================
# Action Figure Views
#
# ActionFigure is a TimeStampedModel (not VerificationMixin) — same shape as
# Book/VideoGame/Podcast: a plain `verified` boolean, no `verification_state`,
# no `.public()` review gate. Modeled directly on BookListView/BookDetailView.
# =============================================================================


class ActionFigureListView(PaginatedListView):
    model = ActionFigure
    template_name = "action_figures.html"
    context_object_name = "action_figures"
    search_fields = ["name", "manufacturer"]
    search_placeholder = "action figures by name or manufacturer..."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Action Figures"
        return context


class ActionFigureDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "action_figure_detail_slug"
    model = ActionFigure
    template_name = "action_figure_detail.html"
    context_object_name = "action_figure"

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("promotion")
            .prefetch_related("featured_wrestlers")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.name
        return context


# =============================================================================
# Theme Song Views
#
# ThemeSong is also a plain TimeStampedModel — no review gate. Same pattern
# as ActionFigure/Book above.
# =============================================================================


class ThemeSongListView(PaginatedListView):
    model = ThemeSong
    template_name = "theme_songs.html"
    context_object_name = "theme_songs"
    search_fields = ["title", "artist"]
    search_placeholder = "theme songs by title or artist..."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Theme Songs"
        return context


class ThemeSongDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "theme_song_detail_slug"
    model = ThemeSong
    template_name = "theme_song_detail.html"
    context_object_name = "theme_song"

    def get_queryset(self):
        return super().get_queryset().prefetch_related("used_by_wrestlers")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.title
        return context


# =============================================================================
# Training School Views
#
# TrainingSchool is also a plain TimeStampedModel — no review gate. Same
# pattern as ActionFigure/ThemeSong/Book above.
# =============================================================================


class TrainingSchoolListView(PaginatedListView):
    model = TrainingSchool
    template_name = "training_schools.html"
    context_object_name = "training_schools"
    search_fields = ["name", "location", "founder"]
    search_placeholder = "training schools by name or location..."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Training Schools"
        return context


class TrainingSchoolDetailView(CanonicalSlugMixin, DetailView):
    slug_url_name = "training_school_detail_slug"
    model = TrainingSchool
    template_name = "training_school_detail.html"
    context_object_name = "training_school"

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("parent_promotion")
            .prefetch_related("notable_trainees")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.object.name
        return context


# =============================================================================
# Authentication Views
# =============================================================================


def check_rate_limit(request, action: str, limit: int = 5, window: int = 300):
    """
    Check if request is within rate limit.

    Args:
        request: The HTTP request
        action: Action name (e.g., 'login', 'signup')
        limit: Max attempts allowed
        window: Time window in seconds (default 5 minutes)

    Returns:
        (is_allowed, attempts_remaining)
    """
    ip = get_client_ip(request)
    cache_key = f"rate_limit:{action}:{ip}"
    attempts = cache.get(cache_key, 0)

    if attempts >= limit:
        return False, 0

    return True, limit - attempts


def increment_rate_limit(request, action: str, window: int = 300):
    """Increment the rate limit counter for an action."""
    ip = get_client_ip(request)
    cache_key = f"rate_limit:{action}:{ip}"
    attempts = cache.get(cache_key, 0)
    cache.set(cache_key, attempts + 1, timeout=window)


def signup(request):
    if request.user.is_authenticated:
        return redirect("index")

    # Rate limit signup attempts: 5 per 10 minutes
    allowed, remaining = check_rate_limit(request, "signup", limit=5, window=600)
    if not allowed:
        messages.error(request, "Too many signup attempts. Please try again later.")
        return render(request, "signup.html", {"form": SignupForm(), "page_title": "Sign Up"})

    if request.method == "POST":
        increment_rate_limit(request, "signup", window=600)
        form = SignupForm(request.POST)
        if form.is_valid():
            # Create user
            user = User.objects.create_user(
                username=form.cleaned_data["username"],
                email=form.cleaned_data["email"],
                password=form.cleaned_data["password1"],
            )
            # Create user profile (email not verified yet)
            UserProfile.objects.create(user=user, email_verified=False, can_contribute=False)

            # Create verification token
            token = EmailVerificationToken.generate_token()
            expiry_hours = getattr(settings, "EMAIL_VERIFICATION_TOKEN_EXPIRY_HOURS", 24)
            EmailVerificationToken.objects.create(
                user=user, token=token, expires_at=timezone.now() + timedelta(hours=expiry_hours)
            )

            # Send verification email
            verification_url = request.build_absolute_uri(f"/verify-email/{token}/")
            try:
                send_mail(
                    subject="Verify your OWDB account",
                    message=f"""Welcome to OWDB - The Open Wrestling Database!

Please click the link below to verify your email address:

{verification_url}

This link will expire in {expiry_hours} hours.

If you didn't create an account on OWDB, you can ignore this email.

And that's the bottom line, 'cause OWDB said so!
""",
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=False,
                )
                messages.success(
                    request, "Account created! Please check your email to verify your account."
                )
            except Exception:
                # Keep the signup, but never drop the failure: logged at ERROR so
                # Sentry's logging integration reports it. It hid a mail outage
                # for weeks when this branch only showed the user a warning.
                logger.exception(
                    "Verification email failed to send on signup (user_id=%s)", user.pk
                )
                messages.warning(
                    request,
                    "Account created, but we could not send verification email. Please contact support.",
                )

            # Log user in but they won't be able to contribute until verified
            login(request, user)
            return redirect("verification_pending")
    else:
        form = SignupForm()
    return render(request, "signup.html", {"form": form, "page_title": "Sign Up"})


def verify_email(request, token):
    """Handle email verification link clicks."""
    try:
        verification = EmailVerificationToken.objects.get(token=token)
        if not verification.is_valid:
            if verification.used:
                messages.info(request, "This verification link has already been used.")
            else:
                messages.error(
                    request, "This verification link has expired. Please request a new one."
                )
            return redirect("login")

        # Mark token as used
        verification.used = True
        verification.save()

        # Update user profile
        profile, created = UserProfile.objects.get_or_create(user=verification.user)
        profile.email_verified = True
        profile.can_contribute = True
        profile.save()

        messages.success(
            request, "Email verified! You can now contribute to OWDB. Welcome to the community!"
        )

        # Log the user in if not already
        if not request.user.is_authenticated:
            login(request, verification.user)

        return redirect("index")

    except EmailVerificationToken.DoesNotExist:
        messages.error(request, "Invalid verification link.")
        return redirect("login")


def verification_pending(request):
    """Show verification pending page."""
    return render(request, "verification_pending.html", {"page_title": "Verify Your Email"})


# Verification emails per hour, for one visitor address and for one target email.
RESEND_LIMIT_PER_ADDRESS = 5
RESEND_LIMIT_PER_EMAIL = 3
RESEND_WINDOW = 3600


@login_required
def resend_verification(request):
    """Resend verification email. Only a POST sends mail."""
    if request.method != "POST":
        return redirect("verification_pending")

    try:
        profile = request.user.profile
        if profile.email_verified:
            messages.info(request, "Your email is already verified!")
            return redirect("account")
    except UserProfile.DoesNotExist:
        UserProfile.objects.create(user=request.user, email_verified=False, can_contribute=False)

    allowed, _ = check_rate_limit(
        request, "resend_verification", limit=RESEND_LIMIT_PER_ADDRESS, window=RESEND_WINDOW
    )
    # Every verification email has a token row, the signup one included. Counting rows
    # holds across Gunicorn workers, which each have their own in-memory cache.
    sent_to_email = EmailVerificationToken.objects.filter(
        user__email__iexact=request.user.email,
        created_at__gt=timezone.now() - timedelta(seconds=RESEND_WINDOW),
    ).count()
    if not allowed or sent_to_email >= RESEND_LIMIT_PER_EMAIL:
        messages.error(request, "Too many verification emails. Please try again in an hour.")
        return redirect("verification_pending")
    increment_rate_limit(request, "resend_verification", window=RESEND_WINDOW)

    # Invalidate old tokens
    EmailVerificationToken.objects.filter(user=request.user, used=False).update(used=True)

    # Create new token
    token = EmailVerificationToken.generate_token()
    expiry_hours = getattr(settings, "EMAIL_VERIFICATION_TOKEN_EXPIRY_HOURS", 24)
    EmailVerificationToken.objects.create(
        user=request.user, token=token, expires_at=timezone.now() + timedelta(hours=expiry_hours)
    )

    # Send email
    verification_url = request.build_absolute_uri(f"/verify-email/{token}/")
    try:
        send_mail(
            subject="Verify your OWDB account",
            message=f"""Hi {request.user.username},

Please click the link below to verify your email address:

{verification_url}

This link will expire in {expiry_hours} hours.

And that's the bottom line, 'cause OWDB said so!
""",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[request.user.email],
            fail_silently=False,
        )
        messages.success(request, "Verification email sent! Please check your inbox.")
    except Exception:
        logger.exception(
            "Verification email failed to send on resend (user_id=%s)", request.user.pk
        )
        messages.error(request, "Failed to send verification email. Please try again later.")

    return redirect("verification_pending")


def login_view(request):
    from django.utils.http import url_has_allowed_host_and_scheme

    if request.user.is_authenticated:
        return redirect("index")

    # Rate limit login attempts: 10 per 5 minutes
    allowed, remaining = check_rate_limit(request, "login", limit=10, window=300)
    if not allowed:
        messages.error(request, "Too many login attempts. Please try again in a few minutes.")
        return render(request, "login.html", {"form": AuthenticationForm(), "page_title": "Login"})

    if request.method == "POST":
        increment_rate_limit(request, "login", window=300)
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            login(request, form.get_user())
            messages.success(request, f"Welcome back, {form.get_user().username}!")
            # Prevent open redirect attacks by validating next URL
            next_url = request.GET.get("next", "")
            if not next_url or not url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
            ):
                next_url = "index"
            return redirect(next_url)
    else:
        form = AuthenticationForm()
    return render(request, "login.html", {"form": form, "page_title": "Login"})


def admin_login(request):
    """Django's admin sign-in, on the same 10 tries per 5 minutes as the site login."""
    if request.method == "POST":
        allowed, _ = check_rate_limit(request, "login", limit=10, window=300)
        if not allowed:
            return HttpResponse(
                "Too many login attempts. Please try again in a few minutes.",
                status=429,
                content_type="text/plain",
            )
        increment_rate_limit(request, "login", window=300)
    return admin.site.login(request)


@require_http_methods(["POST"])
def logout_view(request):
    """Logout requires POST to prevent CSRF attacks via GET links."""
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect("index")


# =============================================================================
# Account & API Key Management
# =============================================================================


@never_cache
@login_required
def account(request):
    # The full key exists only in the response to the POST that created it.
    # The DB keeps a SHA-256 digest and an 8-character prefix, so every later
    # view of this page can show the prefix and nothing more. never_cache
    # keeps that one response out of browser and proxy caches.
    new_api_key = None
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create":
            # Limit to 5 API keys per user
            if APIKey.objects.filter(user=request.user).count() >= 5:
                messages.error(request, "You can only have up to 5 API keys.")
            else:
                name = request.POST.get("key_name", "").strip()[:100] or None
                _, new_api_key = APIKey.create_key(request.user, name=name)
        elif action == "delete":
            key_id = request.POST.get("key_id")
            try:
                api_key = APIKey.objects.get(id=key_id, user=request.user)
                api_key.delete()
                messages.success(request, "API key deleted.")
            except APIKey.DoesNotExist:
                messages.error(request, "API key not found.")
        elif action == "toggle":
            key_id = request.POST.get("key_id")
            try:
                api_key = APIKey.objects.get(id=key_id, user=request.user)
                api_key.is_active = not api_key.is_active
                api_key.save()
                status = "activated" if api_key.is_active else "deactivated"
                messages.success(request, f"API key {status}.")
            except APIKey.DoesNotExist:
                messages.error(request, "API key not found.")

    api_keys = APIKey.objects.filter(user=request.user).order_by("-created_at")
    return render(
        request,
        "account.html",
        {"api_keys": api_keys, "new_api_key": new_api_key, "page_title": "Account"},
    )


# =============================================================================
# User Ratings & Favorites
#
# UserRating (models.py) associates to an entity via a hand-rolled
# (entity_type, entity_id) pair — a string choice + a plain PositiveIntegerField
# PK, NOT Django's contenttypes GenericForeignKey. RATING_ENTITY_MODELS below
# must mirror UserRating.ENTITY_TYPE_CHOICES exactly (test_views.py asserts
# this) so every declared entity_type resolves to a real model for the
# existence check, and so nothing writes an entity_type value the model
# itself doesn't declare.
# =============================================================================

RATING_ENTITY_MODELS = {
    "wrestler": Wrestler,
    "event": Event,
    "match": Match,
    "title": Title,
    "stable": Stable,
    "promotion": Promotion,
    "venue": Venue,
    "tv_show": TVShow,
    "special": Special,
    "book": Book,
    "video_game": VideoGame,
    "podcast": Podcast,
    "theme_song": ThemeSong,
}

# Detail-page URL name for each rating-able entity type, used to link back
# to the entity from "My Favorites". Every entity type in
# RATING_ENTITY_MODELS has a public detail page now (TVShow was the last one
# to get routes), and test_views.py pins that the two maps never drift apart.
RATING_ENTITY_DETAIL_URL_NAMES = {
    "wrestler": "wrestler_detail",
    "event": "event_detail",
    "match": "match_detail",
    "title": "title_detail",
    "stable": "stable_detail",
    "promotion": "promotion_detail",
    "venue": "venue_detail",
    "tv_show": "tv_show_detail",
    "special": "special_detail",
    "book": "book_detail",
    "video_game": "game_detail",
    "podcast": "podcast_detail",
    "theme_song": "theme_song_detail",
}


@login_required
@require_http_methods(["POST"])
def rate_entity(request):
    """
    Single POST endpoint backing the favorite/rating widget
    (partials/rating_widget.html): one <form> with two submit buttons,
    `action=toggle_favorite` or `action=rate`, both landing here.

    Validates entity_type against RATING_ENTITY_MODELS (which mirrors
    UserRating.ENTITY_TYPE_CHOICES) and looks the entity up through
    `.public()` when the model has a review gate, so a rejected/nonexistent
    entity can't collect a rating even via a hand-crafted POST.
    """
    from django.utils.http import url_has_allowed_host_and_scheme

    next_url = request.POST.get("next", "")
    if not next_url or not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = "index"

    entity_type = request.POST.get("entity_type", "")
    entity_id = request.POST.get("entity_id", "")
    action = request.POST.get("action", "")

    model = RATING_ENTITY_MODELS.get(entity_type)
    if model is None or not entity_id.isdigit():
        messages.error(request, "That entity can't be rated.")
        return redirect(next_url)

    manager = model.objects
    queryset = manager.public() if hasattr(manager, "public") else manager.all()
    entity = get_object_or_404(queryset, pk=int(entity_id))

    if action == "toggle_favorite":
        rating_obj, _ = UserRating.objects.get_or_create(
            user=request.user, entity_type=entity_type, entity_id=entity.pk
        )
        rating_obj.is_favorite = not rating_obj.is_favorite
        rating_obj.save(update_fields=["is_favorite", "updated_at"])
        messages.success(
            request, "Added to favorites." if rating_obj.is_favorite else "Removed from favorites."
        )
    elif action == "rate":
        raw_rating = request.POST.get("rating", "").strip()
        if raw_rating == "":
            UserRating.objects.filter(
                user=request.user, entity_type=entity_type, entity_id=entity.pk
            ).update(rating=None)
            messages.success(request, "Rating cleared.")
        elif raw_rating.isdigit() and 1 <= int(raw_rating) <= 10:
            rating_obj, _ = UserRating.objects.get_or_create(
                user=request.user, entity_type=entity_type, entity_id=entity.pk
            )
            rating_obj.rating = int(raw_rating)
            rating_obj.save(update_fields=["rating", "updated_at"])
            messages.success(request, f"Rated {raw_rating}/10.")
        else:
            messages.error(request, "Rating must be between 1 and 10.")
    else:
        messages.error(request, "Unknown rating action.")

    return redirect(next_url)


@login_required
def my_favorites(request):
    """Simple 'My Favorites' page: every entity the user has starred, newest
    first, linking back to each entity's own detail page."""
    favorites = UserRating.objects.filter(user=request.user, is_favorite=True).order_by(
        "-updated_at"
    )

    items = []
    for fav in favorites:
        model = RATING_ENTITY_MODELS.get(fav.entity_type)
        entity = model.objects.filter(pk=fav.entity_id).first() if model else None
        items.append(
            {
                "rating": fav,
                "entity": entity,
                "url_name": RATING_ENTITY_DETAIL_URL_NAMES.get(fav.entity_type),
            }
        )

    return render(request, "favorites.html", {"items": items, "page_title": "My Favorites"})


# =============================================================================
# Health Check (for Docker/Load Balancers)
# =============================================================================

import os

from django.http import JsonResponse
from django.db import connection, transaction

from .checks import sqlite_db_directory

# Name of the throwaway table the readiness probe creates and rolls back. It
# never survives the probe — the CREATE is followed by a DROP and the whole
# transaction is rolled back on top of that.
_WRITE_PROBE_TABLE = "owdb_health_write_probe"


class _ProbeRollback(Exception):
    """Sentinel raised to unwind the readiness write probe's transaction."""


def _check_sqlite_dir_writable():
    """Cheap stand-in for the ROS-1204 failure mode.

    SQLite writes its rollback journal *next to* the database file, so a write
    transaction needs the containing directory to be writable — a permission
    `SELECT 1` never exercises. Under the exact ROS-1204 conditions (DB file
    present and readable, parent directory root:root 0755, app running as
    appuser) `SELECT 1` returns cleanly, and so does `BEGIN IMMEDIATE`: SQLite
    only discovers it cannot write when it goes to create the journal. Both
    were verified against a reproduction before this check was written.

    ``os.access`` is a real permission check against the running uid — it also
    reports False for a read-only mount — so this cannot flap the way an actual
    write can (lock contention, transient ENOSPC). That matters: a probe that
    ever false-negatives on the Docker healthcheck path turns a live site into
    a restart loop the moment anything is wired up to act on the status.

    Returns (ok, detail).
    """
    directory = sqlite_db_directory(settings.DATABASES["default"])
    if directory is None:
        return True, "n/a (no on-disk sqlite file)"
    if os.access(directory, os.W_OK | os.X_OK):
        return True, "writable"
    return False, (
        f"{directory} is not writable by uid {os.getuid()}; every write will "
        f"fail while reads keep succeeding (see ROS-1204)"
    )


def _check_write_transaction():
    """Open a real write transaction against the default DB and roll it back.

    Engine-agnostic, and stricter than the directory check: it also catches a
    read-only Postgres (hot standby, ``default_transaction_read_only``), a
    connection opened read-only, and a SQLite DB file that is itself unwritable
    in a writable directory. Creating a table dirties a page, which is what
    forces SQLite to open the journal — the precise step ROS-1204 died on.

    Nothing survives: the CREATE is followed by a DROP inside the same atomic
    block, and the block is then unwound by ``_ProbeRollback`` regardless.

    A busy database is reported as "busy", not unhealthy. Lock contention means
    somebody else is writing successfully, which is the opposite of the failure
    this is looking for, and calling it unhealthy would be exactly the kind of
    false negative that makes a strict probe dangerous.

    Returns (ok, detail).
    """
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(f"CREATE TABLE {_WRITE_PROBE_TABLE} (id integer)")
                cursor.execute(f"DROP TABLE {_WRITE_PROBE_TABLE}")
            raise _ProbeRollback
    except _ProbeRollback:
        return True, "ok"
    except Exception as e:
        message = str(e).lower()
        if "locked" in message or "busy" in message or "deadlock" in message:
            return True, f"busy (another writer holds the lock): {e}"
        return False, str(e)


def health_check(request):
    """Liveness probe for Docker and load balancers.

    Deliberately cheap — no write, no lock, no added load — because this is the
    endpoint the container healthcheck hits every 30s. `SELECT 1` on its own is
    not enough: it passed straight through all six weeks of ROS-1204, when
    every write was failing. The SQLite directory check closes that specific
    hole at the cost of two syscalls. Use /health/ready/ for the deep check.
    """
    checks = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        checks["database"] = "connected"
    except Exception as e:
        return JsonResponse(
            {"status": "unhealthy", "checks": {"database": str(e)}, "error": str(e)},
            status=503,
        )

    ok, detail = _check_sqlite_dir_writable()
    checks["database_directory"] = detail
    if not ok:
        return JsonResponse({"status": "unhealthy", "checks": checks, "error": detail}, status=503)

    # "database": "connected" is kept for anything already parsing this shape.
    return JsonResponse({"status": "healthy", "database": "connected", "checks": checks})


def health_ready(request):
    """Readiness probe for humans and monitoring — everything /health/ does,
    plus a real write transaction that is rolled back.

    Kept off the container healthcheck path on purpose. It takes a brief write
    lock, so running it every 30s against a live SQLite site trades a real
    (small) risk for information nobody is reading at that frequency.
    """
    checks = {}
    status = 200
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        checks["database"] = "connected"
    except Exception as e:
        checks["database"] = str(e)
        return JsonResponse({"status": "unhealthy", "checks": checks}, status=503)

    for key, check in (
        ("database_directory", _check_sqlite_dir_writable),
        ("database_write", _check_write_transaction),
    ):
        ok, detail = check()
        checks[key] = detail
        if not ok:
            status = 503

    return JsonResponse(
        {"status": "healthy" if status == 200 else "unhealthy", "checks": checks},
        status=status,
    )


# =============================================================================
# Hot 100 Rankings Views
# =============================================================================


class Hot100View(TemplateView):
    """Display the current Hot 100 wrestler rankings."""

    template_name = "hot100.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Get year/month from URL or use current
        year = self.kwargs.get("year")
        month = self.kwargs.get("month")

        if year and month:
            ranking = Hot100Ranking.get_for_month(int(year), int(month))
        else:
            ranking = Hot100Ranking.get_current()

        context["ranking"] = ranking
        context["entries"] = ranking.entries.select_related("wrestler").all() if ranking else []

        # Get available months for navigation
        context["available_rankings"] = (
            Hot100Ranking.objects.filter(is_published=True)
            .values("year", "month")
            .order_by("-year", "-month")[:12]
        )

        return context


class Hot100HistoryView(ListView):
    """List all available Hot 100 rankings."""

    model = Hot100Ranking
    template_name = "hot100_history.html"
    context_object_name = "rankings"
    paginate_by = 12

    def get_queryset(self):
        return Hot100Ranking.objects.filter(is_published=True).order_by("-year", "-month")


# NOTE: A WrestleBot health-check view from origin/main was dropped during
# the merge — it referenced the legacy in-app `owdbapp.wrestlebot` module
# that this PR replaces with the standalone `owdb_django.wrestlebot` app.
# The re-implementation below targets the new app's models.


from django.views.decorators.http import require_GET


@require_GET
def wrestlebot_health(request):
    """
    Health check for the wrestlebot pipeline.

    Returns JSON describing:
      - `healthy`: composite flag — true when bot is enabled, the rate
        limiter has a backend, the extract queue isn't stuck, and recent
        errors are below threshold.
      - `enabled`: WrestleBotConfig['enabled'] (defaults to True).
      - `rate_limiter`: which backend is in use (redis / local fallback).
      - `today`: counts of SourceFetch + FieldProvenance + EarlObservation
        created in the last 24h, plus WrestleBotActivity errors.
      - `queue`: depth of the extract queue (SourceFetch with
        used_at IS NULL), bucketed by entity_type.
      - `totals`: lifetime entity counts.
      - `timestamp`: now, ISO-8601.

    Accessible at: /wrestlebot/health/

    Shape mirrors the legacy in-app endpoint so existing monitoring
    dashboards keep working; field semantics target the new pipeline.
    """
    from datetime import timedelta
    from django.utils import timezone

    from owdb_django.wrestlebot.models import (
        EarlObservation,
        FieldProvenance,
        SourceFetch,
        WrestleBotActivity,
        WrestleBotConfig,
    )

    try:
        now = timezone.now()
        since = now - timedelta(hours=24)

        # `enabled` lives in WrestleBotConfig; absence = enabled (default).
        enabled_cfg = WrestleBotConfig.objects.filter(key="enabled").first()
        enabled = (
            bool(enabled_cfg.value)
            if enabled_cfg is not None
            else WrestleBotConfig.DEFAULTS["enabled"]["value"]
        )

        # Rate-limiter backend: redis-backed means cross-worker coordination,
        # local fallback is process-only. Both keep the limiter functional;
        # only "no backend at all" would block fetching.
        from owdb_django.wrestlebot import rate_limit

        rate_limiter_backend = (
            "redis" if rate_limit._get_redis_client() is not None else "local_fallback"
        )

        # 24h activity counts.
        fetches_today = SourceFetch.objects.filter(fetched_at__gte=since).count()
        provenance_today = FieldProvenance.objects.filter(extracted_at__gte=since).count()
        earl_today = EarlObservation.objects.filter(last_seen__gte=since).count()
        errors_today = WrestleBotActivity.objects.filter(
            created_at__gte=since,
            action_type="error",
        ).count()

        # Extract-queue depth — un-used SourceFetch rows are waiting to be
        # processed. A growing number here means the extract worker is
        # behind; zero/low means it's keeping up.
        queue_qs = SourceFetch.objects.filter(used_at__isnull=True, http_status=200)
        queue_total = queue_qs.count()
        queue_by_type = dict(
            queue_qs.exclude(entity_type__isnull=True)
            .exclude(entity_type="")
            .values_list("entity_type")
            .annotate(c=Count("id"))
            .values_list("entity_type", "c")
        )

        # Lifetime entity counts for quick sanity-checking.
        totals = {
            "wrestlers": Wrestler.objects.count(),
            "events": Event.objects.count(),
            "promotions": Promotion.objects.count(),
            "titles": Title.objects.count(),
            "source_fetches": SourceFetch.objects.count(),
            "field_provenance": FieldProvenance.objects.count(),
            "earl_observations": EarlObservation.objects.count(),
        }

        # Composite health: bot enabled, errors under threshold, queue not
        # absurdly deep. Tune ERRORS / QUEUE caps as we learn the steady-
        # state shape.
        ERROR_BUDGET = 50
        QUEUE_DEPTH_BUDGET = 5000
        healthy = enabled and errors_today < ERROR_BUDGET and queue_total < QUEUE_DEPTH_BUDGET

        return JsonResponse(
            {
                "healthy": healthy,
                "enabled": enabled,
                "rate_limiter": rate_limiter_backend,
                "today": {
                    "fetches": fetches_today,
                    "provenance_rows": provenance_today,
                    "earl_observations": earl_today,
                    "errors": errors_today,
                },
                "queue": {
                    "total": queue_total,
                    "by_entity_type": queue_by_type,
                },
                "totals": totals,
                "timestamp": now.isoformat(),
            }
        )

    except Exception as e:
        return JsonResponse(
            {
                "healthy": False,
                "error": str(e),
                "timestamp": timezone.now().isoformat(),
            },
            status=500,
        )


# Cloudflare's content-signals policy. The edge served this text as robots.txt
# before the app had a route, and an app response replaces it, so it lives here.
ROBOTS_CONTENT_SIGNALS = """# As a condition of accessing this website, you agree to abide by the following
# content signals:

# (a)  If a content-signal = yes, you may collect content for the corresponding
#      use.
# (b)  If a content-signal = no, you may not collect content for the
#      corresponding use.
# (c)  If the website operator does not include a content signal for a
#      corresponding use, the website operator neither grants nor restricts
#      permission via content signal with respect to the corresponding use.

# The content signals and their meanings are:

# search:   building a search index and providing search results (e.g., returning
#           hyperlinks and short excerpts from your website's contents). Search does not
#           include providing AI-generated search summaries.
# ai-input: inputting content into one or more AI models (e.g., retrieval
#           augmented generation, grounding, or other real-time taking of content for
#           generative AI search answers).
# ai-train: training or fine-tuning AI models.

# ANY RESTRICTIONS EXPRESSED VIA CONTENT SIGNALS ARE EXPRESS RESERVATIONS OF
# RIGHTS UNDER ARTICLE 4 OF THE EUROPEAN UNION DIRECTIVE 2019/790 ON COPYRIGHT
# AND RELATED RIGHTS IN THE DIGITAL SINGLE MARKET.
"""


# Paths that serve no public content: the API, sign-in and sign-up flows, and
# account pages that redirect an anonymous visitor to the login page.
ROBOTS_DISALLOW = (
    "/api/",
    "/account/",
    "/login/",
    "/logout/",
    "/signup/",
    "/verify-email/",
    "/verification-pending/",
    "/resend-verification/",
    "/favorites/",
    "/ratings/",
    "/admin/",
)


@require_GET
def robots_txt(request):
    """Cloudflare's content-signals block, then the sitemap line."""
    from django.http import HttpResponse

    disallow = "".join(f"Disallow: {path}\n" for path in ROBOTS_DISALLOW)
    body = (
        ROBOTS_CONTENT_SIGNALS
        + "\nUser-agent: *\n"
        + disallow
        + "\nSitemap: https://wrestlingdb.org/sitemap.xml\n"
    )
    return HttpResponse(body, content_type="text/plain")


@require_GET
def indexnow_key(request, key):
    """Serve the IndexNow key as plain text at /<key>.txt, and only that key."""
    from django.http import Http404, HttpResponse

    configured = getattr(settings, "INDEXNOW_KEY", "")
    if not configured or key != configured:
        raise Http404
    return HttpResponse(configured, content_type="text/plain")
