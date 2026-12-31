from django.contrib import admin
from django.contrib.sitemaps import views as sitemap_views
from django.urls import include, path
from django.views.decorators.cache import cache_page

from owdb_django.owdbapp import views
from owdb_django.owdbapp.sitemaps import SITEMAPS

# Tables are small (largest: about 3,000 rows) but crawlers refetch the sitemap,
# so a one-hour cache keeps those hits off the database.
SITEMAP_CACHE_SECONDS = 3600

urlpatterns = [
    # Admin
    path("admin/login/", views.admin_login),  # Rate limited, so keep this line first
    path("admin/", admin.site.urls),
    # Crawler files
    path("robots.txt", views.robots_txt, name="robots_txt"),
    path("<str:key>.txt", views.indexnow_key, name="indexnow_key"),
    path(
        "sitemap.xml",
        cache_page(SITEMAP_CACHE_SECONDS)(sitemap_views.index),
        {"sitemaps": SITEMAPS, "sitemap_url_name": "sitemap_section"},
        name="sitemap_index",
    ),
    path(
        "sitemap-<section>.xml",
        cache_page(SITEMAP_CACHE_SECONDS)(sitemap_views.sitemap),
        {"sitemaps": SITEMAPS},
        name="sitemap_section",
    ),
    # Homepage
    path("", views.IndexView.as_view(), name="index"),
    # About & Legal
    path("about/", views.AboutView.as_view(), name="about"),
    path("privacy/", views.PrivacyView.as_view(), name="privacy"),
    # Wrestlers
    path("wrestlers/", views.WrestlerListView.as_view(), name="wrestlers"),
    path("wrestlers/<int:pk>/", views.WrestlerDetailView.as_view(), name="wrestler_detail"),
    path("wrestlers/<slug:slug>/", views.WrestlerDetailView.as_view(), name="wrestler_detail_slug"),
    # Promotions
    path("promotions/", views.PromotionListView.as_view(), name="promotions"),
    path("promotions/<int:pk>/", views.PromotionDetailView.as_view(), name="promotion_detail"),
    path(
        "promotions/<slug:slug>/", views.PromotionDetailView.as_view(), name="promotion_detail_slug"
    ),
    # Events
    path("events/", views.EventListView.as_view(), name="events"),
    path("events/<int:pk>/", views.EventDetailView.as_view(), name="event_detail"),
    path("events/<slug:slug>/", views.EventDetailView.as_view(), name="event_detail_slug"),
    # Matches
    path("matches/", views.MatchListView.as_view(), name="matches"),
    path("top/matches/", views.TopMatchesView.as_view(), name="top_matches"),
    path("matches/<int:pk>/", views.MatchDetailView.as_view(), name="match_detail"),
    # Titles
    path("titles/", views.TitleListView.as_view(), name="titles"),
    path("titles/<int:pk>/", views.TitleDetailView.as_view(), name="title_detail"),
    path("titles/<slug:slug>/", views.TitleDetailView.as_view(), name="title_detail_slug"),
    # Venues
    path("venues/", views.VenueListView.as_view(), name="venues"),
    path("venues/<int:pk>/", views.VenueDetailView.as_view(), name="venue_detail"),
    path("venues/<slug:slug>/", views.VenueDetailView.as_view(), name="venue_detail_slug"),
    # Video Games
    path("games/", views.VideoGameListView.as_view(), name="games"),
    path("games/<int:pk>/", views.VideoGameDetailView.as_view(), name="game_detail"),
    path("games/<slug:slug>/", views.VideoGameDetailView.as_view(), name="game_detail_slug"),
    # Podcasts
    path("podcasts/", views.PodcastListView.as_view(), name="podcasts"),
    path("podcasts/<int:pk>/", views.PodcastDetailView.as_view(), name="podcast_detail"),
    path("podcasts/<slug:slug>/", views.PodcastDetailView.as_view(), name="podcast_detail_slug"),
    # Books
    path("books/", views.BookListView.as_view(), name="books"),
    path("books/<int:pk>/", views.BookDetailView.as_view(), name="book_detail"),
    path("books/<slug:slug>/", views.BookDetailView.as_view(), name="book_detail_slug"),
    # Specials
    path("specials/", views.SpecialListView.as_view(), name="specials"),
    path("specials/<int:pk>/", views.SpecialDetailView.as_view(), name="special_detail"),
    path("specials/<slug:slug>/", views.SpecialDetailView.as_view(), name="special_detail_slug"),
    # Stables & Factions
    path("stables/", views.StableListView.as_view(), name="stables"),
    path("stables/<int:pk>/", views.StableDetailView.as_view(), name="stable_detail"),
    path("stables/<slug:slug>/", views.StableDetailView.as_view(), name="stable_detail_slug"),
    # TV Shows (episodes are Events linked through Event.tv_show)
    path("tv-shows/", views.TVShowListView.as_view(), name="tv_shows"),
    path("tv-shows/<int:pk>/", views.TVShowDetailView.as_view(), name="tv_show_detail"),
    path("tv-shows/<slug:slug>/", views.TVShowDetailView.as_view(), name="tv_show_detail_slug"),
    # Podcast Episodes
    path("episodes/<int:pk>/", views.PodcastEpisodeDetailView.as_view(), name="episode_detail"),
    path(
        "episodes/<slug:slug>/",
        views.PodcastEpisodeDetailView.as_view(),
        name="episode_detail_slug",
    ),
    # ---------------------------------------------------------------------
    # Action Figures / Theme Songs / Training Schools — new in the entity
    # expansion pass. wrestlebot already extracts these three types; these
    # routes are the first public views for them.
    # ---------------------------------------------------------------------
    path("action-figures/", views.ActionFigureListView.as_view(), name="action_figures"),
    path(
        "action-figures/<int:pk>/",
        views.ActionFigureDetailView.as_view(),
        name="action_figure_detail",
    ),
    path(
        "action-figures/<slug:slug>/",
        views.ActionFigureDetailView.as_view(),
        name="action_figure_detail_slug",
    ),
    path("theme-songs/", views.ThemeSongListView.as_view(), name="theme_songs"),
    path("theme-songs/<int:pk>/", views.ThemeSongDetailView.as_view(), name="theme_song_detail"),
    path(
        "theme-songs/<slug:slug>/",
        views.ThemeSongDetailView.as_view(),
        name="theme_song_detail_slug",
    ),
    path("training-schools/", views.TrainingSchoolListView.as_view(), name="training_schools"),
    path(
        "training-schools/<int:pk>/",
        views.TrainingSchoolDetailView.as_view(),
        name="training_school_detail",
    ),
    path(
        "training-schools/<slug:slug>/",
        views.TrainingSchoolDetailView.as_view(),
        name="training_school_detail_slug",
    ),
    # ---------------------------------------------------------------------
    # User Ratings & Favorites — favorite/rate toggle (UserRating) and the
    # "My Favorites" account page.
    # ---------------------------------------------------------------------
    path("ratings/", views.rate_entity, name="rate_entity"),
    path("favorites/", views.my_favorites, name="my_favorites"),
    # Hot 100 Rankings
    path("hot100/", views.Hot100View.as_view(), name="hot100"),
    path("hot100/<int:year>/<int:month>/", views.Hot100View.as_view(), name="hot100_month"),
    path("hot100/history/", views.Hot100HistoryView.as_view(), name="hot100_history"),
    # Authentication
    path("signup/", views.signup, name="signup"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    # Email Verification
    path("verify-email/<str:token>/", views.verify_email, name="verify_email"),
    path("verification-pending/", views.verification_pending, name="verification_pending"),
    path("resend-verification/", views.resend_verification, name="resend_verification"),
    # Account
    path("account/", views.account, name="account"),
    # Health check for Docker/load balancers — cheap, hit every 30s.
    path("health/", views.health_check, name="health"),
    # Deeper readiness check for humans and monitoring. Kept off the container
    # healthcheck path because it opens a real write transaction. (ROS-1209)
    path("health/ready/", views.health_ready, name="health_ready"),
    # WrestleBot pipeline health (queue depth, today's activity, errors)
    path("wrestlebot/health/", views.wrestlebot_health, name="wrestlebot_health"),
    # =========================================================================
    # REST API v1 (feat/rest-api-v1). Every route under /api/ is registered
    # in owdb_django/owdbapp/api_urls.py via a DRF router — this include()
    # should be the only line anyone else ever needs to touch here to pull
    # that work in.
    # =========================================================================
    path("api/", include("owdb_django.owdbapp.api_urls")),
]
