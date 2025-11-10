import json
import datetime
import numpy as np
import ee

class CustomJSONEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime.datetime):
            return obj.isoformat()
        if isinstance(obj, datetime.date):
            return obj.isoformat()
        if isinstance(obj, ee.ee_date.Date):
            return obj.format().getInfo() # Convertir ee.Date a string
        if isinstance(obj, ee.ee_array.Array):
            return obj.getInfo() # Convertir ee.Array a lista/valor Python
        if isinstance(obj, ee.ee_number.Number):
            return obj.getInfo() # Convertir ee.Number a int/float Python
        if isinstance(obj, ee.ee_list.List):
            return obj.getInfo() # Convertir ee.List a lista Python
        if isinstance(obj, ee.ee_dictionary.Dictionary):
            return obj.getInfo() # Convertir ee.Dictionary a dict Python
        if isinstance(obj, ee.ee_feature.Feature):
            return obj.getInfo() # Convertir ee.Feature a dict Python
        if isinstance(obj, ee.ee_geometry.Geometry):
            return obj.getInfo() # Convertir ee.Geometry a dict Python
        if isinstance(obj, ee.ee_image.Image):
            # Para ee.Image, no podemos serializar el objeto completo.
            # Si se necesita información de la imagen, se debe extraer explícitamente (e.g., URL de mapa, propiedades).
            # Por ahora, devolver un placeholder o un error si no se maneja.
            return f"<ee.Image object: {obj.id().getInfo() if obj.id() else 'unnamed'}>"
        if isinstance(obj, ee.ee_imagecollection.ImageCollection):
            return f"<ee.ImageCollection object: {obj.size().getInfo()} images>"
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, np.bool_):
            return bool(obj)
        return super().default(obj)
