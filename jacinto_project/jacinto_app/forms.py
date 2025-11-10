from django import forms
from datetime import datetime

class AnalysisForm(forms.Form):
    current_year = datetime.now().year
    MIN_YEAR = 2017

    start_year = forms.IntegerField(
        label="Año de inicio",
        min_value=MIN_YEAR,
        max_value=current_year,
        initial=current_year,
        widget=forms.NumberInput(attrs={'class': 'form-control'})
    )
    start_month = forms.IntegerField(
        label="Mes de inicio",
        min_value=1,
        max_value=12,
        initial=1,
        widget=forms.NumberInput(attrs={'class': 'form-control'})
    )
    end_year = forms.IntegerField(
        label="Año de fin",
        min_value=MIN_YEAR,
        max_value=current_year,
        initial=current_year,
        widget=forms.NumberInput(attrs={'class': 'form-control'})
    )
    end_month = forms.IntegerField(
        label="Mes de fin",
        min_value=1,
        max_value=12,
        initial=datetime.now().month,
        widget=forms.NumberInput(attrs={'class': 'form-control'})
    )

    def clean(self):
        cleaned_data = super().clean()
        start_year = cleaned_data.get('start_year')
        start_month = cleaned_data.get('start_month')
        end_year = cleaned_data.get('end_year')
        end_month = cleaned_data.get('end_month')

        if start_year and start_month and end_year and end_month:
            start_date = datetime(start_year, start_month, 1)
            end_date = datetime(end_year, end_month, 1)

            if end_date < start_date:
                self.add_error(None, "La fecha de fin no puede ser anterior a la fecha de inicio.")
            
            current_date = datetime.now()
            if start_date > current_date:
                self.add_error(None, "La fecha de inicio no puede ser futura.")
            if end_date > current_date:
                self.add_error(None, "La fecha de fin no puede ser futura.")
        return cleaned_data

class AOIUploadForm(forms.Form):
    aoi_file = forms.FileField(
        label="Subir archivo AOI (GeoJSON/KML/SHP)",
        required=False,
        widget=forms.FileInput(attrs={'class': 'form-control'})
    )