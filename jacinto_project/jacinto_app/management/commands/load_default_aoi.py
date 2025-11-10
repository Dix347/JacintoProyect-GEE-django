from django.core.management.base import BaseCommand
from jacinto_app.models import AOI
from django.conf import settings
import os

class Command(BaseCommand):
    help = 'Carga el archivo AOI por defecto (zaiman.json) en la base de datos.'

    def handle(self, *args, **options):
        aoi_file_name = 'zaiman.json'
        aoi_file_path = os.path.join(settings.BASE_DIR.parent, aoi_file_name)

        if not os.path.exists(aoi_file_path):
            self.stdout.write(self.style.ERROR(f"El archivo AOI '{aoi_file_path}' no se encontró. Asegúrate de que esté en la raíz del proyecto."))
            return

        aoi_name = "Zaiman Default AOI"
        aoi, created = AOI.objects.get_or_create(
            name=aoi_name,
            defaults={'file_path': aoi_file_path, 'is_default': True}
        )

        if created:
            self.stdout.write(self.style.SUCCESS(f"AOI '{aoi_name}' cargado exitosamente desde '{aoi_file_path}'."))
        else:
            self.stdout.write(self.style.WARNING(f"AOI '{aoi_name}' ya existe. Actualizando ruta si es necesario."))
            if aoi.file_path != aoi_file_path:
                aoi.file_path = aoi_file_path
                aoi.save()
                self.stdout.write(self.style.SUCCESS(f"Ruta del AOI '{aoi_name}' actualizada a '{aoi_file_path}'."))