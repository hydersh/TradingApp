from django.contrib import admin

from .models import Portfolio, Trade


class TradeInline(admin.TabularInline):
    model = Trade
    extra = 0
    readonly_fields = ("executed_at",)


@admin.register(Portfolio)
class PortfolioAdmin(admin.ModelAdmin):
    list_display = ("name", "cash", "starting_cash", "created_at")
    inlines = [TradeInline]


@admin.register(Trade)
class TradeAdmin(admin.ModelAdmin):
    list_display = ("executed_at", "portfolio", "side", "symbol", "quantity", "price", "strategy")
    list_filter = ("side", "symbol", "strategy")
