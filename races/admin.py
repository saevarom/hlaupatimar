from django.contrib import admin
from django.db.models import Count, Max, Min
from .models import (
    DisciplineKeyword,
    Event,
    Race,
    RaceCorrectionSuggestion,
    RaceDistanceKeyword,
    RaceSeries,
    RaceSurfaceKeyword,
    Result,
    Runner,
    RunnerAlias,
    SourceVisibility,
    Split,
)


@admin.register(SourceVisibility)
class SourceVisibilityAdmin(admin.ModelAdmin):
    list_display = ['source', 'is_public', 'notes', 'updated_at']
    list_editable = ['is_public']
    list_filter = ['is_public']


@admin.register(Runner)
class RunnerAdmin(admin.ModelAdmin):
    list_display = ['name', 'birth_year', 'gender', 'nationality']
    list_filter = ['gender', 'nationality', 'birth_year']
    search_fields = ['name']
    ordering = ['name']


@admin.register(RunnerAlias)
class RunnerAliasAdmin(admin.ModelAdmin):
    list_display = [
        'alias_stable_id',
        'alias_runner_id',
        'source_runner',
        'canonical_runner',
        'is_active',
        'updated_at',
    ]
    list_filter = ['is_active']
    search_fields = ['alias_stable_id', 'source_runner__name', 'canonical_runner__name']
    ordering = ['alias_stable_id']


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ['name', 'date', 'discipline', 'source', 'status', 'cache_status', 'last_processed', 'created_at']
    list_filter = ['discipline', 'source', 'status', 'date', 'last_processed']
    search_fields = ['name', 'url']
    date_hierarchy = 'date'
    ordering = ['-date']
    readonly_fields = ['created_at', 'updated_at', 'html_fetched_at']
    list_per_page = 50
    
    def cache_status(self, obj):
        """Show cache status"""
        if obj.cached_html:
            return f"Cached ({len(obj.cached_html)} chars)"
        return "Not cached"
    cache_status.short_description = "HTML Cache"


@admin.register(RaceSeries)
class RaceSeriesAdmin(admin.ModelAdmin):
    list_display = ['name', 'race_count', 'first_year', 'last_year', 'key', 'updated_at']
    search_fields = ['name', 'key']
    ordering = ['name']
    readonly_fields = ['created_at', 'updated_at']
    actions = ['merge_selected_series']

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _race_count=Count('races'),
            _first_year=Min('races__date'),
            _last_year=Max('races__date'),
        )

    @admin.display(description='Races', ordering='_race_count')
    def race_count(self, obj):
        return obj._race_count

    @admin.display(description='First', ordering='_first_year')
    def first_year(self, obj):
        return obj._first_year.year if obj._first_year else None

    @admin.display(description='Last', ordering='_last_year')
    def last_year(self, obj):
        return obj._last_year.year if obj._last_year else None

    @admin.action(description='Merge selected series into the one with most races')
    def merge_selected_series(self, request, queryset):
        series_list = list(queryset.annotate(n=Count('races')).order_by('-n', 'id'))
        if len(series_list) < 2:
            self.message_user(request, "Select at least two series to merge.")
            return
        target, rest = series_list[0], series_list[1:]
        moved = Race.objects.filter(series__in=rest).update(series=target)
        for series in rest:
            series.delete()
        self.message_user(
            request,
            f"Moved {moved} race(s) into '{target.name}' and deleted {len(rest)} series.",
        )


@admin.register(Race)
class RaceAdmin(admin.ModelAdmin):
    list_display = ['name', 'event', 'series', 'date', 'discipline', 'source', 'race_type', 'location', 'distance_km', 'is_hidden', 'cache_status']
    list_filter = ['is_hidden', 'discipline', 'source', 'race_type', 'date', 'location', 'event__status', 'event__source']
    search_fields = ['name', 'location', 'organizer', 'event__name', 'series__name']
    date_hierarchy = 'date'
    ordering = ['-date']
    readonly_fields = ['created_at', 'updated_at', 'html_fetched_at']
    autocomplete_fields = ['series']

    # Optimize for large datasets
    list_per_page = 50  # Limit items per page
    actions = ['delete_selected', 'group_into_new_series', 'clear_series']  # Explicitly define actions
    list_select_related = ['event', 'series']  # Optimize database queries

    @admin.action(description='Group selected races into a new series')
    def group_into_new_series(self, request, queryset):
        races = list(queryset.order_by('-date'))
        if len(races) < 2:
            self.message_user(request, "Select at least two races to form a series.")
            return
        name = RaceSeries.strip_year(races[0].name) or races[0].name
        series = RaceSeries.objects.create(name=name)
        queryset.update(series=series)
        self.message_user(request, f"Created series '{series.name}' with {len(races)} race(s).")

    @admin.action(description='Remove selected races from their series')
    def clear_series(self, request, queryset):
        cleared = queryset.exclude(series__isnull=True).update(series=None)
        self.message_user(request, f"Removed {cleared} race(s) from their series.")
    
    def cache_status(self, obj):
        """Show cache status"""
        if obj.cached_html:
            return f"Cached ({len(obj.cached_html)} chars)"
        return "Not cached"
    cache_status.short_description = "HTML Cache"
    
    def get_deleted_objects(self, objs, request):
        """
        Override to limit the number of related objects shown during deletion confirmation.
        This helps prevent the DATA_UPLOAD_MAX_NUMBER_FIELDS error.
        """
        try:
            # Get the standard deletion info
            deleted_objects, model_count, perms_needed, protected = super().get_deleted_objects(objs, request)
            
            # If we have too many related objects, truncate the display
            max_display_objects = 100
            if len(deleted_objects) > max_display_objects:
                # Keep first 100 objects and add a summary
                truncated_objects = deleted_objects[:max_display_objects]
                remaining_count = len(deleted_objects) - max_display_objects
                truncated_objects.append(f"... and {remaining_count} more related objects")
                deleted_objects = truncated_objects
            
            return deleted_objects, model_count, perms_needed, protected
        except Exception:
            # Fallback to basic deletion info if there's an error
            return [], {}, set(), []



@admin.register(RaceSurfaceKeyword)
class RaceSurfaceKeywordAdmin(admin.ModelAdmin):
    list_display = ['snippet', 'surface_type', 'priority', 'is_active', 'updated_at']
    list_filter = ['surface_type', 'is_active']
    search_fields = ['snippet', 'notes']
    ordering = ['priority', 'snippet']
    readonly_fields = ['normalized_snippet', 'created_at', 'updated_at']


@admin.register(RaceDistanceKeyword)
class RaceDistanceKeywordAdmin(admin.ModelAdmin):
    list_display = ['snippet', 'distance_km', 'priority', 'is_active', 'updated_at']
    list_filter = ['is_active']
    search_fields = ['snippet', 'notes']
    ordering = ['priority', 'snippet']
    readonly_fields = ['normalized_snippet', 'created_at', 'updated_at']


@admin.register(DisciplineKeyword)
class DisciplineKeywordAdmin(admin.ModelAdmin):
    list_display = ['snippet', 'discipline', 'priority', 'is_active', 'updated_at']
    list_filter = ['discipline', 'is_active']
    search_fields = ['snippet', 'notes']
    ordering = ['priority', 'snippet']
    readonly_fields = ['normalized_snippet', 'created_at', 'updated_at']


@admin.register(RaceCorrectionSuggestion)
class RaceCorrectionSuggestionAdmin(admin.ModelAdmin):
    list_display = [
        'race',
        'status',
        'suggested_surface_type',
        'suggested_distance_km',
        'suggested_discipline',
        'suggested_race_type',
        'submitter_name',
        'created_at',
    ]
    list_filter = ['status', 'suggested_surface_type', 'suggested_discipline', 'suggested_race_type']
    search_fields = ['race__name', 'comment', 'submitter_name', 'submitter_email']
    ordering = ['-created_at']
    actions = ['apply_selected_suggestions', 'reject_selected_suggestions']
    list_select_related = ['race', 'race__event']
    readonly_fields = [
        'race',
        'current_surface_type',
        'current_distance_km',
        'current_discipline',
        'current_race_type',
        'status',
        'reviewed_at',
        'review_notes',
        'suggested_surface_type',
        'suggested_distance_km',
        'suggested_discipline',
        'suggested_race_type',
        'comment',
        'submitter_name',
        'submitter_email',
        'created_at',
        'updated_at',
    ]

    @admin.action(description='Apply selected suggestions and mark as done')
    def apply_selected_suggestions(self, request, queryset):
        applied = 0
        skipped = 0
        for suggestion in queryset.select_related('race__event'):
            if suggestion.status == 'applied':
                skipped += 1
                continue
            suggestion.apply_to_race(review_notes='Applied via admin action.')
            applied += 1

        if applied:
            self.message_user(request, f"Applied {applied} suggestion(s).")
        if skipped:
            self.message_user(request, f"Skipped {skipped} already-applied suggestion(s).")

    @admin.action(description='Reject selected suggestions')
    def reject_selected_suggestions(self, request, queryset):
        rejected = 0
        skipped = 0
        for suggestion in queryset:
            if suggestion.status == 'rejected':
                skipped += 1
                continue
            suggestion.reject(review_notes='Rejected via admin action.')
            rejected += 1

        if rejected:
            self.message_user(request, f"Rejected {rejected} suggestion(s).")
        if skipped:
            self.message_user(request, f"Skipped {skipped} already-rejected suggestion(s).")


class RelatedFieldDropdownFilter(admin.SimpleListFilter):
    title = 'Race'  # Filter title displayed in the sidebar
    parameter_name = 'race_id'  # URL parameter name
    template = 'admin/dropdown_filter.html'

    def lookups(self, request, model_admin):
        # Return a list of tuples: (value, human-readable name)
        # These will be the options in the dropdown
        return [(obj.id, str(obj)) for obj in Race.objects.all().order_by('-date')]

    def queryset(self, request, queryset):
        # Filter the queryset based on the selected value
        if self.value():
            return queryset.filter(race__id=self.value())
        return queryset

@admin.register(Result)
class ResultAdmin(admin.ModelAdmin):
    list_display = ['get_participant_name', 'get_gender', 'race', 'finish_time', 'status']
    list_filter = ['status', 'race__source', RelatedFieldDropdownFilter, 'race__date', 'race__race_type', 'runner__gender']
    search_fields = ['runner__name', 'participant_name', 'club']
    ordering = ['race', 'finish_time']
    date_hierarchy = 'race__date'
    list_per_page = 100  # Limit items per page for performance
    list_select_related = ['race', 'runner']  # Optimize database queries
    
    def get_participant_name(self, obj):
        return obj.runner.name if obj.runner else obj.participant_name
    get_participant_name.short_description = 'Participant Name'
    
    def get_gender(self, obj):
        return obj.runner.gender if obj.runner else ''
    get_gender.short_description = 'Gender'
    
    def get_queryset(self, request):
        """Optimize queryset for admin list view"""
        return super().get_queryset(request).select_related('race', 'runner')


@admin.register(Split)
class SplitAdmin(admin.ModelAdmin):
    list_display = ['get_participant_name', 'get_race_name', 'split_name', 'split_time']
    list_filter = ['split_name', 'result__race__date']
    search_fields = ['result__runner__name', 'result__participant_name', 'split_name']
    ordering = ['result', 'split_time']
    list_per_page = 100
    list_select_related = ['result__race', 'result__runner']
    
    def get_participant_name(self, obj):
        return obj.result.runner.name if obj.result.runner else obj.result.participant_name
    get_participant_name.short_description = 'Participant'
    
    def get_race_name(self, obj):
        return obj.result.race.name
    get_race_name.short_description = 'Race'
    
    def get_queryset(self, request):
        """Optimize queryset for admin list view"""
        return super().get_queryset(request).select_related('result__race', 'result__runner')
