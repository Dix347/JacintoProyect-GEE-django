import ee
import os
import pandas as pd
from datetime import datetime
import calendar
import geopandas as gpd
import folium
import sqlite3
import matplotlib
matplotlib.use('Agg') # Usar el backend 'Agg' para evitar problemas con el hilo principal de la GUI
import matplotlib.pyplot as plt
from sklearn.linear_model import LinearRegression # Se mantendrá por si se necesita para otros análisis
import base64
from io import BytesIO
from sklearn.ensemble import RandomForestRegressor # Importar Random Forest Regressor
import numpy as np # Necesario para np.sin y np.cos
from jacinto_app.models import AOI # Importar el modelo AOI

# Configuración de GEE (se inicializará una vez en Django)
# ee.Authenticate() # Esto no debe ejecutarse en cada solicitud web
# ee.Initialize(project='animated-moon-464300-d0') # Se inicializará en settings o al inicio de la app

OUTPUT_DIR = 'results'
os.makedirs(OUTPUT_DIR, exist_ok=True)

DB_NAME = os.path.join('db.sqlite3')

def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def create_tables():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS monthly_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            aoi_id INTEGER NOT NULL, -- Nueva columna para el ID del AOI
            year INTEGER NOT NULL,
            month INTEGER NOT NULL,
            ndvi_mean REAL,
            temp_mean_c REAL,
            precip_total_mm REAL,
            dewpoint_mean_c REAL,
            date_str TEXT,
            season TEXT,
            UNIQUE(user_id, aoi_id, year, month) -- Actualizar la restricción UNIQUE
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_monthly_data_date_str ON monthly_data (date_str);')
    conn.commit()
    conn.close()
    print(f"Base de datos SQLite '{DB_NAME}' y tabla 'monthly_data' aseguradas.")

# Llamar a la función para crear las tablas al inicio (se puede mover a un signal o management command en Django)
create_tables()

def load_aoi(file_path):
    """
    Lee AOI con GeoPandas, lo reproyecta a WGS84 (EPSG:4326) y devuelve ee.Geometry.
    Soporta Polygon o MultiPolygon (usa el primero).
    """
    gdf = gpd.read_file(file_path)
    if gdf.crs is None or gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)
    geom = gdf.geometry.iloc[0]

    def polygon_from(poly):
        coords = list(poly.exterior.coords)
        return ee.Geometry.Polygon(coords)

    if geom.geom_type == 'Polygon':
        return polygon_from(geom)
    elif geom.geom_type == 'MultiPolygon':
        poly = list(geom.geoms)[0]
        return polygon_from(poly)
    else:
        raise ValueError(f'Tipo de geometría no soportado: {geom.geom_type}')

def mask_clouds_s2_sr(image):
    """ Enmascara nubes en Sentinel-2 SR usando QA60 (bit10 clouds, bit11 cirrus). """
    qa = image.select('QA60')
    cloud_bit_mask  = 1 << 10
    cirrus_bit_mask = 1 << 11
    mask = qa.bitwiseAnd(cloud_bit_mask).eq(0).And(qa.bitwiseAnd(cirrus_bit_mask).eq(0))
    return image.updateMask(mask)

def add_indices(image):
    """ Añade NDVI y NDWI. """
    ndvi = image.normalizedDifference(['B8', 'B4']).rename('NDVI')
    ndwi = image.normalizedDifference(['B3', 'B8']).rename('NDWI')
    return image.addBands([ndvi, ndwi])

def get_s2_collection(aoi, start_date, end_date):
    """ Colección Sentinel-2 SR filtrada y preprocesada (nubes + índices). """
    col = (ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED')
           .filterBounds(aoi)
           .filterDate(start_date, end_date)
           .map(mask_clouds_s2_sr)
           .map(add_indices))
    return col

def get_monthly_climate_stats(aoi, start_year, start_month, end_year, end_month, fast_mode=False):
    """
    Estadísticas mensuales de ERA5-Land:
      - Temperatura media a 2m (°C)
      - Punto de rocío medio a 2m (°C)
      - Precipitación total (mm)
    """
    climate_data = []
    current_system_year = datetime.now().year
    current_system_month = datetime.now().month

    for year in range(start_year, end_year + 1):
        months_to_process = []
        
        # Determinar el mes de inicio para el año actual del bucle
        month_start = 1
        if year == start_year:
            month_start = start_month
        
        # Determinar el mes de fin para el año actual del bucle
        month_end = 12
        if year == end_year:
            month_end = end_month
        
        # Ajustar el mes de fin si el año es el actual del sistema para evitar datos futuros
        if year == current_system_year:
            month_end = min(month_end, current_system_month)
        
        for m in range(month_start, month_end + 1):
            months_to_process.append(m)
        
        if fast_mode:
            months_to_process = [months_to_process[0]] if months_to_process else []

        for m in months_to_process:
            start = ee.Date.fromYMD(year, m, 1)
            end = start.advance(1, 'month')

            era5 = (ee.ImageCollection('ECMWF/ERA5_LAND/MONTHLY_AGGR')
                    .filterBounds(aoi)
                    .filterDate(start, end))

            if era5.size().getInfo() == 0:
                print(f"No hay datos ERA5-Land para {year}-{m:02d}. Omitiendo.")
                continue

            temp_c = era5.select('temperature_2m').mean().subtract(273.15).rename('temp_mean_c')
            dew_c  = era5.select('dewpoint_temperature_2m').mean().subtract(273.15).rename('dewpoint_mean_c')
            precip_mm = era5.select('total_precipitation_sum').mean().multiply(1000).rename('precip_total_mm')

            clim = temp_c.addBands([dew_c, precip_mm])

            stats = clim.reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=aoi,
                scale=1000,
                maxPixels=1e13,
                bestEffort=True
            ).getInfo() or {}

            if not all(k in stats for k in ['temp_mean_c','dewpoint_mean_c','precip_total_mm']):
                print(f"No hay clima para {year}-{m:02d}. Omitiendo.")
                continue

            climate_data.append({
                'year': year,
                'month': m,
                'temp_mean_c': stats['temp_mean_c'],
                'precip_total_mm': stats['precip_total_mm'],
                'dewpoint_mean_c': stats['dewpoint_mean_c']
            })
    return climate_data

def get_season(month):
    """Determina la estación del año para el hemisferio sur."""
    if 12 <= month or month <= 2:
        return 'Verano'
    elif 3 <= month <= 5:
        return 'Otoño'
    elif 6 <= month <= 8:
        return 'Invierno'
    elif 9 <= month <= 11:
        return 'Primavera'
    return 'Desconocido'

def monthly_composites_stats(col, aoi, start_date, end_date, fast_mode=False, gee_scale=20):
    """
    Calcula estadísticas mensuales (NDVI, temperatura, precipitación) sobre un AOI
    usando colecciones satelitales.
    """
    
    # Crear rango de fechas
    # Para incluir el mes final completo, no restamos 1 a la diferencia de meses.
    months = ee.List.sequence(0, ee.Date(end_date).difference(ee.Date(start_date), 'month'))
    
    def month_comp(m):
        start = ee.Date(start_date).advance(m, 'month')
        end = start.advance(1, 'month')

        # Colección filtrada en ese mes
        comp = col.filterDate(start, end).mean().clip(aoi)

        # Verificar si NDVI existe (server-side)
        band_names = comp.bandNames()
        has_ndvi = band_names.contains('NDVI')

        # Si no tiene NDVI → devolver null (se filtra después)
        return ee.Algorithms.If(
            has_ndvi,
            ee.Feature(None, {
                'date': start.format('YYYY-MM'),
                'ndvi_mean': comp.reduceRegion(
                    reducer=ee.Reducer.mean(),
                    geometry=aoi,
                    scale=gee_scale, # Usar la escala proporcionada
                    maxPixels=1e13
                ).get('NDVI')
            }),
            None
        )
    
    # Mapear sobre meses
    summaries = months.map(month_comp)
    summaries = ee.FeatureCollection(summaries) # No filtrar por notNull aquí, permitir que los meses sin datos tengan ndvi_mean como None
    
    # Convertir a lista de diccionarios Python
    summary_list_ee = summaries.getInfo()
    
    formatted_list = []
    for feature in summary_list_ee['features']:
        if feature and 'properties' in feature:
            props = feature['properties']
            # Convertir la fecha de 'YYYY-MM' a 'YYYY', 'MM'
            if 'date' in props:
                year_month = props['date'].split('-')
                props['year'] = int(year_month[0])
                props['month'] = int(year_month[1])
                del props['date'] # Eliminar la clave 'date' si ya no es necesaria
            formatted_list.append(props)

    return formatted_list

def run_gee_analysis(user_id, aoi_id, start_year, start_month, end_year, end_month, aoi_file, fast_mode=False, gee_scale=20):
    """
    Función principal para ejecutar el análisis de GEE, adaptada para Django.
    """
    # Autenticación e inicialización de GEE (asegurarse de que se haga una vez por proceso o de forma segura)
    # ee.Authenticate() # No aquí
    # ee.Initialize(project='animated-moon-464300-d0') # No aquí

    # Fechas
    start_date_str = f"{start_year:04d}-{start_month:02d}-01"
    last_day_end_month = calendar.monthrange(end_year, end_month)[1]
    end_date_str = f"{end_year:04d}-{end_month:02d}-{last_day_end_month:02d}"

    # Cargar AOI
    aoi_obj = AOI.objects.get(id=aoi_id)
    aoi_gee_geometry = load_aoi(aoi_obj.file_path)
    print('AOI cargado.')

    # Colección Sentinel-2
    col = get_s2_collection(aoi_gee_geometry, start_date_str, end_date_str)
    print(f'Colección Sentinel-2 preparada para {start_date_str} a {end_date_str}.')

    # NDVI y Clima
    summary_list = monthly_composites_stats(col, aoi_gee_geometry, start_date_str, end_date_str, fast_mode, gee_scale)
    climate_summary_list = get_monthly_climate_stats(aoi_gee_geometry, start_year, start_month, end_year, end_month, fast_mode=fast_mode)

    df_ndvi = pd.DataFrame(summary_list)
    df_climate = pd.DataFrame(climate_summary_list)

    print(f"df_ndvi antes de merge: {df_ndvi.head()}")
    print(f"df_climate antes de merge: {df_climate.head()}")

    if not df_ndvi.empty and not df_climate.empty:
        df = pd.merge(df_ndvi, df_climate, on=['year','month'], how='left')
    elif not df_ndvi.empty:
        df = df_ndvi.copy()
        print("No se encontraron datos climáticos para el período seleccionado.")
    elif not df_climate.empty:
        df = df_climate.copy()
        print("No se encontraron datos de NDVI para el período seleccionado.")
        conclusions.append(f"Advertencia: No se encontraron datos de NDVI para el período {start_year}-{start_month} a {end_year}-{end_month}. Tenga en cuenta que Sentinel-2 está disponible desde marzo de 2017 y la disponibilidad de imágenes sin nubes puede ser limitada en los primeros años.")
    else:
        df = pd.DataFrame()
        print("No se encontraron datos de NDVI ni climáticos para el período seleccionado.")
        conclusions.append(f"Advertencia: No se encontraron datos de NDVI ni climáticos para el período {start_year}-{start_month} a {end_year}-{end_month}. Tenga en cuenta que Sentinel-2 está disponible desde marzo de 2017 y la disponibilidad de imágenes sin nubes puede ser limitada en los primeros años.")

    print(f"df_merged después de merge: {df.head()}")

    # Orden temporal correcto y guardado en SQLite
    if not df.empty:
        df = df.sort_values(['year','month']).reset_index(drop=True)
        df['date_str'] = df.apply(lambda r: f"{int(r['year']):04d}-{int(r['month']):02d}-01", axis=1)
        df['season'] = df['month'].apply(get_season)

        # Añadir user_id y aoi_id al DataFrame para el guardado
        df['user_id'] = user_id
        df['aoi_id'] = aoi_id

        conn = get_db_connection()
        try:
            # Eliminar datos existentes para el user_id, aoi_id y el rango de fechas
            cursor = conn.cursor()
            cursor.execute("""
                DELETE FROM monthly_data
                WHERE user_id = ? AND aoi_id = ?
                  AND (year > ? OR (year = ? AND month >= ?))
                  AND (year < ? OR (year = ? AND month <= ?))
            """, (user_id, aoi_id, start_year, start_year, start_month, end_year, end_year, end_month))
            conn.commit()
            
            # Insertar el DataFrame completo
            df.to_sql('monthly_data', conn, if_exists='append', index=False,
                      dtype={'user_id': 'INTEGER', 'aoi_id': 'INTEGER',
                             'year': 'INTEGER', 'month': 'INTEGER',
                             'ndvi_mean': 'REAL', 'temp_mean_c': 'REAL',
                             'precip_total_mm': 'REAL', 'dewpoint_mean_c': 'REAL',
                             'date_str': 'TEXT', 'season': 'TEXT'})
            print(f"Resumen combinado guardado/actualizado en la base de datos SQLite '{DB_NAME}'.")
        except Exception as e:
            print(f"Error al guardar/actualizar datos en SQLite: {e}")
        finally:
            conn.close()
    else:
        print("No se generaron datos para el período seleccionado.")
    
    # Recuperar datos de la base de datos para visualización y análisis
    conn = get_db_connection()
    
    start_date_sql = f"{int(start_year):04d}-{int(start_month):02d}-01"
    last_day_end_month = calendar.monthrange(end_year, end_month)[1]
    end_date_sql = f"{int(end_year):04d}-{int(end_month):02d}-{last_day_end_month:02d}"

    query = """
    SELECT * FROM monthly_data
    WHERE user_id = ? AND aoi_id = ?
      AND date(date_str) BETWEEN date(?) AND date(?)
    ORDER BY year, month
    """
    df_results = pd.read_sql_query(query, conn, params=(user_id, aoi_id, start_date_sql, end_date_sql))
    conn.close()
    
    if not df_results.empty:
        df_results['date'] = pd.to_datetime(df_results['date_str'])
        df_results['season'] = df_results['month'].apply(get_season)
    else:
        print("No se pudieron recuperar datos de la base de datos para el período seleccionado.")
        # conclusions.append(f"Advertencia: No se pudieron recuperar datos de la base de datos para el período {start_year}-{start_month} a {end_year}-{end_month}.")
        # La lista de conclusiones ya no se inicializa aquí, se maneja en generate_analysis_results_from_df

    return generate_analysis_results_from_df(df_results, aoi_obj)
def generate_analysis_results_from_df(df_results, aoi_obj):
    """
    Genera el mapa, gráficos y conclusiones a partir de un DataFrame de resultados.
    """
    conclusions = [] # Inicializar la lista de conclusiones
    map_html = None
    graphs = {}
    prediction_graph = None
    ndvi_max_image_url = None
    ndvi_min_image_url = None

    # Cargar AOI de GEE
    aoi = load_aoi(aoi_obj.file_path)

    # Generar mapa Folium
    m = folium.Map() # Inicializar sin ubicación ni zoom_start fijos

    # Obtener los límites del AOI para centrar el mapa
    aoi_bounds = aoi.bounds().getInfo()['coordinates'][0]
    min_lon = aoi_bounds[0][0]
    min_lat = aoi_bounds[0][1]
    max_lon = aoi_bounds[2][0]
    max_lat = aoi_bounds[2][1]

    # Ajustar el mapa a los límites del AOI
    m.fit_bounds([[min_lat, min_lon], [max_lat, max_lon]])

    folium.GeoJson(aoi.getInfo(), name='AOI').add_to(m)
    map_html = m._repr_html_()

    # Generar gráficos y convertirlos a base64
    if not df_results.empty and 'ndvi_mean' in df_results.columns:
        # Evolución NDVI
        plt.figure(figsize=(10,5))
        plt.plot(df_results['date'], df_results['ndvi_mean'], marker='o')
        plt.title(f"Evolución del NDVI promedio en el AOI ({df_results['date'].min().strftime('%Y-%m-%d')} a {df_results['date'].max().strftime('%Y-%m-%d')})")
        plt.xlabel("Fecha"); plt.ylabel("NDVI promedio"); plt.grid(True)
        buf = BytesIO()
        plt.savefig(buf, format='png', dpi=75)
        plt.close()
        graphs['ndvi_evolution'] = base64.b64encode(buf.getvalue()).decode('utf-8')

        # Cambio mes a mes
        df_results['ndvi_change'] = df_results['ndvi_mean'].diff()

        # Cambio NDVI vs Temperatura
        if 'temp_mean_c' in df_results.columns:
            plt.figure(figsize=(10,5))
            plt.scatter(df_results['temp_mean_c'], df_results['ndvi_change'])
            plt.title("Cambio de NDVI vs Temperatura media")
            plt.xlabel("Temperatura media (°C)"); plt.ylabel("Δ NDVI mensual"); plt.grid(True)
            buf = BytesIO()
            plt.savefig(buf, format='png', dpi=75)
            plt.close()
            graphs['ndvi_temp_change'] = base64.b64encode(buf.getvalue()).decode('utf-8')

        # Cambio NDVI vs Precipitación
        if 'precip_total_mm' in df_results.columns:
            plt.figure(figsize=(10,5))
            plt.scatter(df_results['precip_total_mm'], df_results['ndvi_change'])
            plt.title("Cambio de NDVI vs Precipitación mensual")
            plt.xlabel("Precipitación (mm)"); plt.ylabel("Δ NDVI mensual"); plt.grid(True)
            buf = BytesIO()
            plt.savefig(buf, format='png', dpi=75)
            plt.close()
            graphs['ndvi_precip_change'] = base64.b64encode(buf.getvalue()).decode('utf-8')

    # Predicción IA
    if not df_results.empty and {'ndvi_mean','temp_mean_c','precip_total_mm'}.issubset(df_results.columns):
        df_results = df_results.sort_values('date').reset_index(drop=True)
        df_results['ndvi_prev'] = df_results['ndvi_mean'].shift(1)
        df_model = df_results.dropna(subset=['ndvi_prev','temp_mean_c','precip_total_mm','ndvi_mean']).copy()

        if not df_model.empty:
            df_model['date_ordinal'] = df_model['date'].map(datetime.toordinal)

            X = df_model[['ndvi_prev','temp_mean_c','precip_total_mm','date_ordinal']]
            y = df_model['ndvi_mean']

            model = LinearRegression().fit(X, y)
            df_model['ndvi_predicted'] = model.predict(X)

            plt.figure(figsize=(12,5))
            plt.plot(df_model['date'], df_model['ndvi_mean'], marker='o', label='Real')
            plt.plot(df_model['date'], df_model['ndvi_predicted'], linestyle='--', label='Predicho')
            plt.title('NDVI real vs predicho'); plt.xlabel('Fecha'); plt.ylabel('NDVI'); plt.grid(True); plt.legend()
            buf = BytesIO()
            plt.savefig(buf, format='png')
            plt.close()
            prediction_graph = base64.b64encode(buf.getvalue()).decode('utf-8')

            # Graficar tambiAcn predicciA3n para meses anteriores junto con el NDVI real
            try:
                features = ['ndvi_prev','temp_mean_c','precip_total_mm','month_sin', 'month_cos', 'year_scaled']
                X_hist = df_model[features]
                df_model['ndvi_predicted_hist'] = model.predict(X_hist)

                plt.figure(figsize=(12,6))
                # NDVI real (histA3rico)
                plt.plot(df_model['date'], df_model['ndvi_mean'], marker='o', label='NDVI HistA3rico (Real)')
                # NDVI predicho para histA3rico (in-sample)
                plt.plot(df_model['date'], df_model['ndvi_predicted_hist'], linestyle='--', marker='x', label='NDVI Predicho (HistA3rico)')
                # NDVI predicho futuro
                if not df_future_predictions.empty:
                    plt.plot(df_future_predictions['date'], df_future_predictions['ndvi_predicted'], linestyle='--', marker='x', label='NDVI Predicho (Futuro)')

                plt.title(f'NDVI Real y Predicho (HistA3rico y Futuro) con {model_name}')
                plt.xlabel('Fecha')
                plt.ylabel('NDVI')
                plt.grid(True)
                plt.legend()
                buf = BytesIO()
                plt.savefig(buf, format='png', dpi=75)
                plt.close()
                # Sobrescribe el grA-fico anterior con el combinado solicitado
                prediction_graph = base64.b64encode(buf.getvalue()).decode('utf-8')
            except Exception:
                # Si algo falla, se mantiene el grA-fico original
                pass
        else:
            print("No hay datos suficientes para entrenar el modelo (tras crear ndvi_prev).")

    # Imágenes de NDVI para el período de mayor y menor NDVI
    if not df_results.empty and 'ndvi_mean' in df_results.columns:
        best_period = df_results.sort_values('ndvi_mean', ascending=False).iloc[0]
        worst_period = df_results.sort_values('ndvi_mean', ascending=True).iloc[0]

        conclusions.append(f"Mes y año con NDVI promedio más alto: {int(best_period['month'])}/{int(best_period['year'])} en temporada de {best_period['season']}")
        conclusions.append(f"Mes y año con NDVI promedio más bajo: {int(worst_period['month'])}/{int(worst_period['year'])} en temporada de {worst_period['season']}")

        # Generar imagen para el período de mayor NDVI
        best_period_start_date = ee.Date.fromYMD(int(best_period['year']), int(best_period['month']), 1)
        best_period_end_date = best_period_start_date.advance(1, 'month')
        best_ndvi_image = get_s2_collection(aoi, best_period_start_date, best_period_end_date).mean().select('NDVI').clip(aoi)

        # Visualización del NDVI
        ndvi_vis = {'min': -0.2, 'max': 0.9, 'palette': ['red', 'orange', 'yellow', 'green', 'darkgreen']}
        ndvi_max_image_url = best_ndvi_image.getMapId(ndvi_vis)['tile_fetcher'].url_format
        # Generar imagen para el período de menor NDVI
        worst_period_start_date = ee.Date.fromYMD(int(worst_period['year']), int(worst_period['month']), 1)
        worst_period_end_date = worst_period_start_date.advance(1, 'month')
        worst_ndvi_image = get_s2_collection(aoi, worst_period_start_date, worst_period_end_date).mean().select('NDVI').clip(aoi)
        ndvi_min_image_url = worst_ndvi_image.getMapId(ndvi_vis)['tile_fetcher'].url_format

        if 'precip_total_mm' in df_results.columns:
            max_precip_period = df_results.loc[df_results['precip_total_mm'].idxmax()]
            conclusions.append(f"Mes y año con la tasa de lluvias más alta: {int(max_precip_period['month'])}/{int(max_precip_period['year'])} ({max_precip_period['precip_total_mm']:.2f} mm)")
            conclusions.append(f"Lluvias en el período de NDVI más alto: {best_period['precip_total_mm']:.2f} mm")
            conclusions.append(f"Lluvias en el período de NDVI más bajo: {worst_period['precip_total_mm']:.2f} mm")

        if 'temp_mean_c' in df_results.columns:
            conclusions.append(f"Temperatura en el período de NDVI más alto: {best_period['temp_mean_c']:.2f} °C")
            conclusions.append(f"Temperatura en el período de NDVI más bajo: {worst_period['temp_mean_c']:.2f} °C")

        if 'ndvi_change' in df_results.columns and 'season' in df_results.columns:
            season_growth = df_results.groupby('season')['ndvi_change'].mean().dropna()
            if not season_growth.empty:
                best_growth_season = season_growth.idxmax()
                conclusions.append(f"Estación con la mayor tasa de crecimiento de NDVI: {best_growth_season} (crecimiento promedio: {season_growth.max():.3f})")

    return {
        'df_results': df_results.to_dict('records') if not df_results.empty else [],
        'map_html': map_html,
        'graphs': graphs,
        'prediction_graph': prediction_graph,
        'conclusions': conclusions,
        'ndvi_max_image_url': ndvi_max_image_url,
        'ndvi_min_image_url': ndvi_min_image_url
    }

def get_user_history(user_id):
    """
    Recupera el historial de búsqueda de un usuario.
    """
    conn = get_db_connection()
    df_history = pd.read_sql_query(f"SELECT *, aoi_id FROM monthly_data WHERE user_id = {user_id} ORDER BY year DESC, month DESC", conn)
    conn.close()
    return df_history.to_dict('records') if not df_history.empty else []

def run_future_predictions():
    """
    Función para generar predicciones futuras del crecimiento del jacinto usando Random Forest Regressor.
    La predicción es general y no depende de un usuario o AOI específico.
    """
    # Recuperar todos los datos históricos disponibles para entrenar el modelo
    conn = get_db_connection()
    df_history = pd.read_sql_query(f"SELECT * FROM monthly_data ORDER BY year, month", conn)
    conn.close()

    prediction_graph = None
    future_predictions_data = []
    conclusions = []

    if not df_history.empty and {'ndvi_mean','temp_mean_c','precip_total_mm'}.issubset(df_history.columns):
        df_history['date'] = pd.to_datetime(df_history['date_str'])
        df_history = df_history.sort_values('date').reset_index(drop=True)
        
        # Ingeniería de características para Random Forest
        df_history['ndvi_prev'] = df_history['ndvi_mean'].shift(1)
        df_history['month_sin'] = np.sin(2 * np.pi * df_history['month'] / 12)
        df_history['month_cos'] = np.cos(2 * np.pi * df_history['month'] / 12)
        df_history['year_scaled'] = (df_history['year'] - df_history['year'].min()) / (df_history['year'].max() - df_history['year'].min())

        # Usar solo los últimos 5 meses de datos históricos para el entrenamiento y visualización
        df_model_full = df_history.dropna(subset=['ndvi_prev','temp_mean_c','precip_total_mm','ndvi_mean', 'month_sin', 'month_cos', 'year_scaled']).copy()
        df_model = df_model_full.tail(5).copy() # Últimos 5 meses para el gráfico y entrenamiento

        if not df_model.empty and len(df_model) >= 2: # Necesita al menos 2 puntos de datos para regresión
            features = ['ndvi_prev','temp_mean_c','precip_total_mm','month_sin', 'month_cos', 'year_scaled']
            X = df_model[features]
            y = df_model['ndvi_mean']

            model = None
            model_name = ""

            if len(df_model) >= 5: # Usar Random Forest si hay suficientes datos
                model = RandomForestRegressor(n_estimators=100, random_state=42)
                model_name = "Random Forest Regressor"
            else: # Usar Linear Regression como fallback para menos datos
                model = LinearRegression()
                model_name = "Linear Regression"
            
            model.fit(X, y)

            # Generar datos futuros (próximos 3 meses desde la fecha actual)
            current_date = datetime.now()
            last_historical_date = df_history['date'].max()
            
            # Si la última fecha histórica es anterior a la fecha actual, empezar las predicciones desde la fecha actual
            start_prediction_date = last_historical_date if last_historical_date > pd.to_datetime(current_date.strftime('%Y-%m-01')) else pd.to_datetime(current_date.strftime('%Y-%m-01'))
            
            future_dates = [start_prediction_date + pd.DateOffset(months=i) for i in range(1, 4)] # Próximos 3 meses
            
            future_climate_data = []
            for f_date in future_dates:
                # Usar promedios de los últimos 12 meses del historial para simular clima futuro
                avg_temp = df_history['temp_mean_c'].tail(12).mean() if not df_history.empty else 20
                avg_precip = df_history['precip_total_mm'].tail(12).mean() if not df_history.empty else 100
                future_climate_data.append({
                    'date': f_date,
                    'temp_mean_c': avg_temp,
                    'precip_total_mm': avg_precip,
                    'month': f_date.month,
                    'year': f_date.year
                })
            df_future_climate = pd.DataFrame(future_climate_data)

            # Añadir características de tiempo para datos futuros
            df_future_climate['month_sin'] = np.sin(2 * np.pi * df_future_climate['month'] / 12)
            df_future_climate['month_cos'] = np.cos(2 * np.pi * df_future_climate['month'] / 12)
            
            # Escalar el año futuro usando los min/max del historial completo
            min_year_full = df_history['year'].min()
            max_year_full = df_history['year'].max()
            df_future_climate['year_scaled'] = (df_future_climate['year'] - min_year_full) / (max_year_full - min_year_full)
            df_future_climate['year_scaled'] = df_future_climate['year_scaled'].clip(lower=0, upper=1)


            # Preparar datos para la predicción futura
            last_ndvi_mean = df_model_full['ndvi_mean'].iloc[-1] # Usar el último NDVI del historial completo
            
            future_ndvi_predictions = []
            current_ndvi_prev = last_ndvi_mean

            for index, row in df_future_climate.iterrows():
                future_X_row = pd.DataFrame([[current_ndvi_prev, row['temp_mean_c'], row['precip_total_mm'], row['month_sin'], row['month_cos'], row['year_scaled']]],
                                            columns=features)
                
                predicted_ndvi = model.predict(future_X_row)[0]
                future_ndvi_predictions.append({
                    'date': row['date'],
                    'ndvi_predicted': predicted_ndvi
                })
                current_ndvi_prev = predicted_ndvi # El NDVI predicho se convierte en el 'ndvi_prev' para la siguiente predicción

            df_future_predictions = pd.DataFrame(future_ndvi_predictions)

            # Combinar datos históricos (últimos 5 meses) y predicciones (próximos 2 meses) para el gráfico
            df_combined = pd.concat([df_model[['date', 'ndvi_mean']], df_future_predictions.rename(columns={'ndvi_predicted': 'ndvi_mean'})], ignore_index=True)
            df_combined['type'] = ['Real'] * len(df_model) + ['Predicción'] * len(df_future_predictions)

            plt.figure(figsize=(12,6))
            plt.plot(df_combined[df_combined['type'] == 'Real']['date'], df_combined[df_combined['type'] == 'Real']['ndvi_mean'], marker='o', label='NDVI Histórico (últimos 5 meses)')
            plt.plot(df_combined[df_combined['type'] == 'Predicción']['date'], df_combined[df_combined['type'] == 'Predicción']['ndvi_mean'], linestyle='--', marker='x', label='NDVI Predicho (próximos 2 meses)')
            plt.title(f'NDVI Histórico y Predicciones Futuras con {model_name}'); plt.xlabel('Fecha'); plt.ylabel('NDVI'); plt.grid(True); plt.legend()
            buf = BytesIO()
            plt.savefig(buf, format='png', dpi=75)
            plt.close()
            prediction_graph = base64.b64encode(buf.getvalue()).decode('utf-8')

            # Redraw with solid prediction line (historical + future) alongside real NDVI
            try:
                # In-sample prediction for recent historical months
                X_hist = df_model[features]
                y_hist_pred = model.predict(X_hist)
                df_hist_pred = pd.DataFrame({'date': df_model['date'].values, 'ndvi_predicted': y_hist_pred})

                if not df_future_predictions.empty:
                    df_pred_full = pd.concat([df_hist_pred, df_future_predictions[['date','ndvi_predicted']]], ignore_index=True)
                else:
                    df_pred_full = df_hist_pred.copy()

                plt.figure(figsize=(12,6))
                plt.plot(df_model['date'], df_model['ndvi_mean'], marker='o', label='NDVI Historico (Real)')
                plt.plot(df_pred_full['date'], df_pred_full['ndvi_predicted'], marker='x', label='NDVI Predicho (Historico + Futuro)')
                plt.title(f'NDVI Real y Predicho (Historico y Futuro) con {model_name}')
                plt.xlabel('Fecha')
                plt.ylabel('NDVI')
                plt.grid(True)
                plt.legend()
                buf = BytesIO()
                plt.savefig(buf, format='png', dpi=75)
                plt.close()
                prediction_graph = base64.b64encode(buf.getvalue()).decode('utf-8')
            except Exception:
                # Keep the previous graph if something fails
                pass

            # Conclusiones de predicciones futuras
            if not df_future_predictions.empty:
                best_future_pred = df_future_predictions.loc[df_future_predictions['ndvi_predicted'].idxmax()]
                worst_future_pred = df_future_predictions.loc[df_future_predictions['ndvi_predicted'].idxmin()]
                conclusions.append(f"Predicción — mayor NDVI futuro: {best_future_pred['date'].strftime('%Y-%m')} ({best_future_pred['ndvi_predicted']:.3f})")
                conclusions.append(f"Predicción — menor NDVI futuro: {worst_future_pred['date'].strftime('%Y-%m')} ({worst_future_pred['ndvi_predicted']:.3f})")
        else:
            conclusions.append("No hay datos históricos suficientes para entrenar el modelo de predicción (Random Forest).")
    else:
        conclusions.append("No hay datos históricos suficientes para generar predicciones futuras.")

    return {
        'prediction_graph': prediction_graph,
        'future_predictions_data': future_predictions_data, # Puedes añadir más detalles si es necesario
        'conclusions': conclusions
    }
