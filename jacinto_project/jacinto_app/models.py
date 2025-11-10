from django.db import models
from django.contrib.auth.models import User

class AOI(models.Model):
    name = models.CharField(max_length=255, unique=True)
    file_path = models.CharField(max_length=255) # Ruta al archivo GeoJSON/KML/SHP
    is_default = models.BooleanField(default=False)

    def __str__(self):
        return self.name

class SearchHistory(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    aoi = models.ForeignKey(AOI, on_delete=models.CASCADE)
    start_date = models.DateField()
    end_date = models.DateField()
    search_date = models.DateTimeField(auto_now_add=True)
    results_data = models.JSONField(null=True, blank=True) # Para guardar un resumen de los resultados
    satisfied = models.BooleanField(null=True, blank=True)  # Feedback opcional del usuario (True/False)
    dissatisfaction_reason = models.CharField(max_length=50, null=True, blank=True)  # Motivo si no esta satisfecho
    dissatisfaction_other = models.TextField(null=True, blank=True)  # Texto libre si el motivo es 'other'

    def __str__(self):
        return f"Búsqueda de {self.user.username} en {self.aoi.name} ({self.start_date} a {self.end_date})"

class MonthlyData(models.Model):
    aoi = models.ForeignKey(AOI, on_delete=models.CASCADE)
    date = models.DateField()
    value = models.FloatField()

    class Meta:
        unique_together = ('aoi', 'date')
        verbose_name_plural = "Monthly Data"

    def __str__(self):
        return f"Datos mensuales para {self.aoi.name} en {self.date.strftime('%Y-%m')}"
