from django.apps import AppConfig
import ee

class JacintoAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'jacinto_app'

    def ready(self):
        # Inicializar Earth Engine cuando la aplicación Django esté lista
        try:
            ee.Initialize(project='animated-moon-464300-d0')
            print('GEE autenticado e inicializado en Django.')
        except Exception as e:
            print(f"Error al inicializar GEE: {e}")
            # Considerar un manejo de errores más robusto para producción
