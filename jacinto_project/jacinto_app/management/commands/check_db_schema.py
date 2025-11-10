from django.core.management.base import BaseCommand
import sqlite3
import os
from jacinto_app.gee_functions import DB_NAME

class Command(BaseCommand):
    help = 'Muestra el esquema de la tabla monthly_data en gee_data.db'

    def handle(self, *args, **options):
        db_path = DB_NAME
        self.stdout.write(f"Intentando conectar a la base de datos: {db_path}")
        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(monthly_data)")
            schema = cursor.fetchall()
            conn.close()
            
            if schema:
                self.stdout.write(self.style.SUCCESS("Esquema de la tabla 'monthly_data':"))
                for col in schema:
                    self.stdout.write(f"  {col}")
            else:
                self.stdout.write(self.style.WARNING("La tabla 'monthly_data' no existe o no tiene columnas."))
        except sqlite3.OperationalError as e:
            self.stdout.write(self.style.ERROR(f"Error al conectar o consultar la base de datos: {e}"))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Ocurrió un error inesperado: {e}"))