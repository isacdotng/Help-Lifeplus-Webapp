from django.contrib import admin
from .models import SiteBranding, User, UserProfile
from django.contrib.auth.admin import UserAdmin

# Register your models here.

class CustomUserAdmin(UserAdmin):
    list_display = ('email', 'first_name', 'last_name', 'username', 'role', 'is_active')
    ordering = ('-date_joined',)
    filter_horizontal = ()
    list_filter = ()
    fieldsets = ()


    

admin.site.register(User, CustomUserAdmin)
admin.site.register(UserProfile )


@admin.register(SiteBranding)
class SiteBrandingAdmin(admin.ModelAdmin):
    fieldsets = (
        ('Logos', {
            'fields': ('primary_logo', 'inverse_logo', 'favicon'),
        }),
        ('Contact details', {
            'fields': ('contact_phone', 'contact_address'),
        }),
        ('Social media', {
            'fields': (
                'facebook_url', 'instagram_url', 'twitter_url',
                'linkedin_url', 'youtube_url', 'whatsapp_url',
            ),
        }),
        ('Record information', {
            'fields': ('updated_at',),
        }),
    )
    readonly_fields = ('updated_at',)

    def has_add_permission(self, request):
        return not SiteBranding.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False
