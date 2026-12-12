from django.urls import path

from . import views

app_name = "trading"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("stock/<str:symbol>/", views.stock_detail, name="stock"),
    path("scanner/", views.scanner, name="scanner"),
    path("portfolio/", views.portfolio_view, name="portfolio"),
    path("portfolio/reset/", views.reset_portfolio, name="reset_portfolio"),
    path("search/", views.search, name="search"),
    path("universe/", views.universe_view, name="universe"),
    path("api/top/", views.api_top, name="api_top"),
    path("api/universe/", views.api_universe, name="api_universe"),
]
