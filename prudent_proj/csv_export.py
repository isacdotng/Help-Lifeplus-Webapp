import csv

from django.http import HttpResponse
from django.utils import timezone


class CSVExportMixin:
    """Mix into an existing admin ListView to turn it into a CSV download of
    the same (filtered) queryset, instead of a paginated HTML page.

    Subclasses set `csv_filename_prefix` and implement `get_csv_headers()` /
    `get_csv_row(obj)`. Permission checks and filtering come from whatever
    ListView this is mixed in front of.
    """

    csv_filename_prefix = 'export'

    def get_csv_headers(self):
        raise NotImplementedError

    def get_csv_row(self, obj):
        raise NotImplementedError

    def get(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        response = HttpResponse(content_type='text/csv')
        filename = f'{self.csv_filename_prefix}_{timezone.now():%Y%m%d%H%M%S}.csv'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow(self.get_csv_headers())
        for obj in queryset:
            writer.writerow(self.get_csv_row(obj))

        return response
