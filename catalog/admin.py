from django.contrib import admin

from django.utils import timezone

from .models import Brand, Category, FlashSale, Product, ProductImage, ProductVariant, Review, WishlistItem


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "parent", "icon", "sort_order"]
    list_editable = ["icon", "sort_order"]
    list_filter = ["parent"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    """Sellers create brands by typing them. Fix spelling here; a product whose brand is deleted keeps no brand."""
    list_display = ["name", "product_count"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}

    def get_queryset(self, request):
        from django.db.models import Count
        return super().get_queryset(request).annotate(n=Count("products"))

    @admin.display(description="products", ordering="n")
    def product_count(self, obj):
        return obj.n


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 0


class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 0
    fields = ["name", "price", "stock", "is_active"]  # the order is automatic (see order_variants)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    class Media:
        js = ["js/option-presets.js"]

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "variant_label":
            from .forms import OptionTypeWidget
            kwargs["widget"] = OptionTypeWidget()
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    list_display = ["name", "store", "category", "brand", "price", "stock", "is_active", "is_featured", "created_at"]
    list_editable = ["is_active", "is_featured"]
    list_filter = ["is_active", "sales_channel", "is_featured", "category", "store"]
    search_fields = ["name", "store__name", "brand__name"]
    prepopulated_fields = {"slug": ["name"]}
    autocomplete_fields = ["category", "brand"]
    list_select_related = ["store", "category", "brand"]
    inlines = [ProductVariantInline, ProductImageInline]

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        from .forms import order_variants
        order_variants(form.instance)
        form.instance.sync_stock()  # with options, stock is their total
    actions = ["unlist"]

    @admin.action(description="Unlist selected products")
    def unlist(self, request, queryset):
        n = queryset.update(is_active=False)
        self.message_user(request, f"{n} product(s) unlisted.")


@admin.register(FlashSale)
class FlashSaleAdmin(admin.ModelAdmin):
    list_display = ["product", "sale_price", "normal_price", "starts_at", "ends_at", "sold", "quantity", "state", "is_active"]
    list_filter = ["is_active", "starts_at"]
    list_editable = ["is_active"]
    search_fields = ["product__name", "product__store__name"]
    autocomplete_fields = ["product"]
    readonly_fields = ["sold", "created_at"]
    list_select_related = ["product"]
    date_hierarchy = "starts_at"
    fields = ["product", "sale_price", "starts_at", "ends_at", "quantity", "is_active", "sold", "created_at"]

    @admin.display(description="Normal price")
    def normal_price(self, obj):
        return obj.product.price

    @admin.display(description="Now")
    def state(self, obj):
        now = timezone.now()
        if not obj.is_active:
            return "Off"
        if obj.starts_at > now:
            return "Upcoming"
        if obj.ends_at <= now:
            return "Ended"
        return "Sold out" if obj.remaining == 0 else f"Live ({obj.remaining} left)"


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ["product", "user", "rating", "created_at"]
    list_filter = ["rating"]
    search_fields = ["product__name", "user__email", "comment"]
    raw_id_fields = ["product", "user"]


@admin.register(WishlistItem)
class WishlistItemAdmin(admin.ModelAdmin):
    list_display = ["product", "user", "created_at"]
    search_fields = ["product__name", "user__email"]
    list_select_related = ["product", "user"]
    autocomplete_fields = ["product"]
    raw_id_fields = ["user"]
