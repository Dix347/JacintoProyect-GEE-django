# -*- coding: utf-8 -*-
# ===============================================================
# Herramienta Optimizada para Monitoreo de Jacinto de Agua
# (Sentinel-2 + ERA5 + IA) - Versión corregida
# ===============================================================

# -----------------------------
# 1) Autenticación e Inicialización de Earth Engine
# -----------------------------
import ee
ee.Authenticate()
# Cambiá el project si te aplica o dejalo vacío: ee.Initialize()
ee.Initialize(project='animated-moon-464300-d0')
print('GEE autenticado e inicializado.')

# -----------------------------
# 2) Imports, parámetros y utilidades
# -----------------------------
import os
import pandas as pd
from datetime import datetime
import calendar

# Obtener el año y mes actual para los límites de fecha
CURRENT_YEAR = datetime.now().year
CURRENT_MONTH = datetime.now().month
MIN_YEAR = 2013
import geopandas as gpd
import folium
import sqlite3

OUTPUT_DIR = 'results'
os.makedirs(OUTPUT_DIR, exist_ok=True)

DB_NAME = os.path.join('db.sqlite3')

def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row # Permite acceder a las columnas por nombre
    return conn

def create_tables():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS monthly_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            month INTEGER NOT NULL,
            ndvi_mean REAL,
            temp_mean_c REAL,
            precip_total_mm REAL,
            dewpoint_mean_c REAL,
            date_str TEXT,
            season TEXT,
            UNIQUE(year, month)
        )
    ''')
    conn.commit()
    conn.close()
    print(f"Base de datos SQLite '{DB_NAME}' y tabla 'monthly_data' aseguradas.")

# Llamar a la función para crear las tablas al inicio
create_tables()

# ⚠️ Cambiá esta ruta al AOI que estés usando
AOI_FILE = 'zaiman.json'   # GeoJSON/KML/SHP; puede estar en /content/drive/...

# Si querés pruebas rápidas, poné True (solo procesa enero por año)
FAST_MODE = False

# Fechas con input seguro y validaciones
while True:
    try:
        start_year = int(input(f"Ingrese el año de inicio (entre {MIN_YEAR} y {CURRENT_YEAR}, ej. 2023): "))
        start_month = int(input("Ingrese el mes de inicio (1-12, ej. 1 para enero): "))

        if not (MIN_YEAR <= start_year <= CURRENT_YEAR):
            raise ValueError(f"El año de inicio debe estar entre {MIN_YEAR} y {CURRENT_YEAR}.")
        if not (1 <= start_month <= 12):
            raise ValueError("Mes de inicio inválido (debe ser entre 1 y 12).")
        
        # Validar que la fecha de inicio no sea futura
        if start_year == CURRENT_YEAR and start_month > CURRENT_MONTH:
            raise ValueError("El mes de inicio no puede ser futuro.")

        START_DATE = f"{start_year:04d}-{start_month:02d}-01"
        break
    except ValueError as e:
        print(f"Entrada incorrecta para la fecha de inicio: {e}. Intente de nuevo.")

while True:
    try:
        end_year = int(input(f"Ingrese el año de fin (entre {MIN_YEAR} y {CURRENT_YEAR}, ej. 2023): "))
        end_month = int(input("Ingrese el mes de fin (1-12, ej. 12 para diciembre): "))

        if not (MIN_YEAR <= end_year <= CURRENT_YEAR):
            raise ValueError(f"El año de fin debe estar entre {MIN_YEAR} y {CURRENT_YEAR}.")
        if not (1 <= end_month <= 12):
            raise ValueError("Mes de fin inválido (debe ser entre 1 y 12).")

        # Validar que la fecha de fin no sea futura
        if end_year == CURRENT_YEAR and end_month > CURRENT_MONTH:
            raise ValueError("El mes de fin no puede ser futuro.")

        # Validar que la fecha de fin no sea anterior a la fecha de inicio
        start_date_obj = datetime.strptime(START_DATE, "%Y-%m-%d")
        end_date_obj = datetime.strptime(f"{end_year:04d}-{end_month:02d}-01", "%Y-%m-%d")

        if end_date_obj < start_date_obj:
            raise ValueError("La fecha de fin no puede ser anterior a la fecha de inicio.")

        last_day = calendar.monthrange(end_year, end_month)[1]
        END_DATE = f"{end_year:04d}-{end_month:02d}-{last_day:02d}"
        break
    except ValueError as e:
        print(f"Entrada incorrecta para la fecha de fin: {e}. Intente de nuevo.")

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

def get_monthly_climate_stats(aoi, start_year, end_year):
    """
    Estadísticas mensuales de ERA5-Land:
      - Temperatura media a 2m (°C)
      - Punto de rocío medio a 2m (°C)
      - Precipitación total (mm)
    """
    climate_data = []
    for year in range(start_year, end_year + 1):
        months = range(1, 13) if not FAST_MODE else [1]
        for m in months:
            start = ee.Date.fromYMD(year, m, 1)
            end = start.advance(1, 'month')

            era5 = (ee.ImageCollection('ECMWF/ERA5_LAND/MONTHLY_AGGR')
                    .filterBounds(aoi)
                    .filterDate(start, end))

            # Verificar si la colección ERA5 está vacía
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

def monthly_composites_stats(col, aoi, start_date, end_date):
    """
    Calcula estadísticas mensuales (NDVI, temperatura, precipitación) sobre un AOI
    usando colecciones satelitales.
    """
    import ee
    
    # Crear rango de fechas
    months = ee.List.sequence(0, ee.Date(end_date).difference(ee.Date(start_date), 'month').subtract(1))
    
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
                    scale=20,
                    maxPixels=1e13
                ).get('NDVI')
            }),
            None
        )
    
    # Mapear sobre meses
    summaries = months.map(month_comp)
    summaries = ee.FeatureCollection(summaries).filter(ee.Filter.notNull(['ndvi_mean']))
    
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


# -----------------------------
# 3) Ejecución principal
# -----------------------------
# Cargar AOI
aoi = load_aoi(AOI_FILE)
print('AOI cargado.')

# Colección Sentinel-2
col = get_s2_collection(aoi, START_DATE, END_DATE)
print('Colección Sentinel-2 preparada.')

# NDVI y Clima
summary_list = monthly_composites_stats(col, aoi, START_DATE, END_DATE)
climate_summary_list = get_monthly_climate_stats(aoi, int(START_DATE[:4]), int(END_DATE[:4]))

df_ndvi = pd.DataFrame(summary_list)
df_climate = pd.DataFrame(climate_summary_list)

if not df_ndvi.empty and not df_climate.empty:
    df = pd.merge(df_ndvi, df_climate, on=['year','month'], how='left')
elif not df_ndvi.empty:
    df = df_ndvi.copy()
    print("No se encontraron datos climáticos para el período seleccionado.")
elif not df_climate.empty:
    df = df_climate.copy()
    print("No se encontraron datos de NDVI para el período seleccionado.")
else:
    df = pd.DataFrame()
    print("No se encontraron datos de NDVI ni climáticos para el período seleccionado.")

# Orden temporal correcto y guardado en SQLite
if not df.empty:
    df = df.sort_values(['year','month']).reset_index(drop=True)
    df['date_str'] = df.apply(lambda r: f"{int(r['year']):04d}-{int(r['month']):02d}-01", axis=1)
    df['season'] = df['month'].apply(get_season) # Asegurarse de que la columna 'season' esté presente

    conn = get_db_connection()
    cursor = conn.cursor()
    for index, row in df.iterrows():
        try:
            cursor.execute('''
                INSERT INTO monthly_data (year, month, ndvi_mean, temp_mean_c, precip_total_mm, dewpoint_mean_c, date_str, season)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                int(row['year']),
                int(row['month']),
                row.get('ndvi_mean'),
                row.get('temp_mean_c'),
                row.get('precip_total_mm'),
                row.get('dewpoint_mean_c'),
                row['date_str'],
                row['season']
            ))
        except sqlite3.IntegrityError:
            cursor.execute('''
                UPDATE monthly_data
                SET ndvi_mean = ?, temp_mean_c = ?, precip_total_mm = ?, dewpoint_mean_c = ?, date_str = ?, season = ?
                WHERE year = ? AND month = ?
            ''', (
                row.get('ndvi_mean'),
                row.get('temp_mean_c'),
                row.get('precip_total_mm'),
                row.get('dewpoint_mean_c'),
                row['date_str'],
                row['season'],
                int(row['year']),
                int(row['month'])
            ))
    conn.commit()
    conn.close()
    print(f"Resumen combinado guardado/actualizado en la base de datos SQLite '{DB_NAME}'.")
else:
    print("No se generaron datos para el período seleccionado.")

# Recuperar datos de la base de datos para visualización y análisis
conn = get_db_connection()
df = pd.read_sql_query(f"SELECT * FROM monthly_data WHERE (year BETWEEN {int(START_DATE[:4])} AND {int(END_DATE[:4])}) AND (month BETWEEN {int(START_DATE[5:7])} AND {int(END_DATE[5:7])}) ORDER BY year, month", conn)
conn.close()

if not df.empty:
    df['date'] = pd.to_datetime(df['date_str'])
    df['season'] = df['month'].apply(get_season) # Asegurarse de que la columna 'season' esté presente
else:
    print("No se pudieron recuperar datos de la base de datos para el período seleccionado.")


# -----------------------------
# 4) Visualización rápida (mapa con AOI)
# -----------------------------
m = folium.Map(location=[-27.45, -55.9], zoom_start=12)
folium.GeoJson(aoi.getInfo(), name='AOI').add_to(m)
m

# -----------------------------
# 5) Organización de resultados (HTML + descarga de miniaturas)
# -----------------------------
# HTML con enlaces
html_path = os.path.join(OUTPUT_DIR, f'thumbnails_{START_DATE}_to_{END_DATE}.html')
with open(html_path, 'w', encoding='utf-8') as f:
    f.write('<h2>Miniaturas NDVI mensuales</h2>\n')
    if not df.empty and 'thumb_url' in df.columns: # 'thumb_url' no se guarda en DB, se asume que se genera en tiempo real o se omite
        for _, row in df.iterrows():
            y = int(row['year']) if 'year' in row else 0
            mth = int(row['month']) if 'month' in row else 0
            url = row.get('thumb_url', '')
            if isinstance(url, str) and url:
                f.write(f"<div><b>{y}-{mth:02d}</b>: <a href='{url}' target='_blank'>Ver miniatura</a></div>\n")
print('HTML con miniaturas:', html_path)

# Descarga de miniaturas
import urllib.request
os.makedirs(os.path.join(OUTPUT_DIR, 'thumbnails'), exist_ok=True)

if not df.empty and 'thumb_url' in df.columns: # 'thumb_url' no se guarda en DB, se asume que se genera en tiempo real o se omite
    for _, row in df.iterrows():
        url = row.get('thumb_url')
        if not isinstance(url, str) or not url:
            continue
        y = int(row['year']) if 'year' in row else 0
        mth = int(row['month']) if 'month' in row else 0
        out_file = os.path.join(OUTPUT_DIR, 'thumbnails', f"NDVI_{y}_{mth:02d}.png")
        if not os.path.exists(out_file):
            try:
                urllib.request.urlretrieve(url, out_file)
                print(f"Miniatura guardada: {out_file}")
            except Exception as e:
                print(f"Error descargando {url}: {e}")
        else:
            print(f"Miniatura ya existe, omitiendo: {out_file}")

# Mostrar miniaturas inline
from IPython.display import Image, display
import glob
for file in sorted(glob.glob(os.path.join(OUTPUT_DIR, 'thumbnails', "*.png"))):
    print(file)
    display(Image(filename=file))

# -----------------------------
# 6) Gráficos (evolución y relaciones con clima)
# -----------------------------
import matplotlib.pyplot as plt

if not df.empty and 'ndvi_mean' in df.columns:
    # Eje temporal real
    # df['date'] ya se creó al recuperar de la DB
    # df['season'] ya se creó al recuperar de la DB

    # Evolución NDVI
    plt.figure(figsize=(10,5))
    plt.plot(df['date'], df['ndvi_mean'], marker='o')
    plt.title(f"Evolución del NDVI promedio en el AOI ({START_DATE} a {END_DATE})")
    plt.xlabel("Fecha"); plt.ylabel("NDVI promedio"); plt.grid(True); plt.show()

    # Cambio mes a mes
    df['ndvi_change'] = df['ndvi_mean'].diff()

    # Cambio NDVI vs Temperatura
    if 'temp_mean_c' in df.columns:
        plt.figure(figsize=(10,5))
        plt.scatter(df['temp_mean_c'], df['ndvi_change'])
        plt.title("Cambio de NDVI vs Temperatura media")
        plt.xlabel("Temperatura media (°C)"); plt.ylabel("Δ NDVI mensual"); plt.grid(True); plt.show()

    # Cambio NDVI vs Precipitación
    if 'precip_total_mm' in df.columns:
        plt.figure(figsize=(10,5))
        plt.scatter(df['precip_total_mm'], df['ndvi_change'])
        plt.title("Cambio de NDVI vs Precipitación mensual")
        plt.xlabel("Precipitación (mm)"); plt.ylabel("Δ NDVI mensual"); plt.grid(True); plt.show()
else:
    print("No hay datos de NDVI para graficar.")

print("\n===== DEPURACIÓN DE DATOS =====")
print("Columnas disponibles:", df.columns.tolist())
print("Cantidad de filas:", len(df))
print("Primeras 5 filas:")
print(df.head())
print("==============================\n")

# -----------------------------
# 7) IA: Predicción simple (regresión lineal estable)
# -----------------------------
if not df.empty and {'ndvi_mean','temp_mean_c','precip_total_mm'}.issubset(df.columns):
    from sklearn.linear_model import LinearRegression

    df = df.sort_values('date').reset_index(drop=True)
    df['ndvi_prev'] = df['ndvi_mean'].shift(1)
    df_model = df.dropna(subset=['ndvi_prev','temp_mean_c','precip_total_mm','ndvi_mean']).copy()

    if not df_model.empty:
        df_model['date_ordinal'] = df_model['date'].map(datetime.toordinal)

        X = df_model[['ndvi_prev','temp_mean_c','precip_total_mm','date_ordinal']]
        y = df_model['ndvi_mean']

        model = LinearRegression().fit(X, y)
        df_model['ndvi_predicted'] = model.predict(X)

        # Mejor período predicho
        best_pred = df_model.loc[df_model['ndvi_predicted'].idxmax()]
        print(f"🌱 Predicción — mayor NDVI predicho: {int(best_pred['year'])}-{int(best_pred['month']):02d}  ({best_pred['ndvi_predicted']:.3f})")

        # Curva real vs predicha
        plt.figure(figsize=(12,5))
        plt.plot(df_model['date'], df_model['ndvi_mean'], marker='o', label='Real')
        plt.plot(df_model['date'], df_model['ndvi_predicted'], linestyle='--', label='Predicho')
        plt.title('NDVI real vs predicho'); plt.xlabel('Fecha'); plt.ylabel('NDVI'); plt.grid(True); plt.legend(); plt.show()
    else:
        print("No hay datos suficientes para entrenar el modelo (tras crear ndvi_prev).")
else:
    print("No hay columnas suficientes para IA (ndvi_mean, temp_mean_c, precip_total_mm).")

# -----------------------------
# 8) Conclusiones automáticas
# -----------------------------
if not df.empty and 'ndvi_mean' in df.columns:
    best_period = df.sort_values('ndvi_mean', ascending=False).iloc[0]
    worst_period = df.sort_values('ndvi_mean', ascending=True).iloc[0]
    print(f"Mes y año con NDVI promedio más alto: {int(best_period['month'])}/{int(best_period['year'])} en temporada de {best_period['season']}")
    print(f"Mes y año con NDVI promedio más bajo: {int(worst_period['month'])}/{int(worst_period['year'])} en temporada de {worst_period['season']}")

    # Información adicional de clima
    if 'precip_total_mm' in df.columns:
        max_precip_period = df.loc[df['precip_total_mm'].idxmax()]
        print(f"Mes y año con la tasa de lluvias más alta: {int(max_precip_period['month'])}/{int(max_precip_period['year'])} ({max_precip_period['precip_total_mm']:.2f} mm)")

        print(f"Lluvias en el período de NDVI más alto: {best_period['precip_total_mm']:.2f} mm")
        print(f"Lluvias en el período de NDVI más bajo: {worst_period['precip_total_mm']:.2f} mm")
    else:
        print("No hay datos de precipitación para mostrar.")

    if 'temp_mean_c' in df.columns:
        print(f"Temperatura en el período de NDVI más alto: {best_period['temp_mean_c']:.2f} °C")
        print(f"Temperatura en el período de NDVI más bajo: {worst_period['temp_mean_c']:.2f} °C")
    else:
        print("No hay datos de temperatura para mostrar.")

    if 'ndvi_change' in df.columns and 'season' in df.columns:
        # Calcular la tasa de crecimiento promedio por estación
        season_growth = df.groupby('season')['ndvi_change'].mean().dropna()
        if not season_growth.empty:
            best_growth_season = season_growth.idxmax()
            print(f"Estación con la mayor tasa de crecimiento de NDVI: {best_growth_season} (crecimiento promedio: {season_growth.max():.3f})")
        else:
            print("No hay datos suficientes para calcular la tasa de crecimiento por estación.")
    else:
        print("No hay datos de cambio de NDVI o estación para calcular la tasa de crecimiento por estación.")
else:
    print('No se generaron estadísticas. Revisa filtros o AOI.')

# -----------------------------
# 4) Visualización rápida (mapa con AOI)
# -----------------------------
m = folium.Map(location=[-27.45, -55.9], zoom_start=12)
folium.GeoJson(aoi.getInfo(), name='AOI').add_to(m)
m

# -----------------------------
# 5) Organización de resultados (HTML + descarga de miniaturas)
# -----------------------------
# HTML con enlaces
html_path = os.path.join(OUTPUT_DIR, f'thumbnails_{START_DATE}_to_{END_DATE}.html')
with open(html_path, 'w', encoding='utf-8') as f:
    f.write('<h2>Miniaturas NDVI mensuales</h2>\n')
    if not df.empty and 'thumb_url' in df.columns:
        for _, row in df.iterrows():
            y = int(row['year']) if 'year' in row else 0
            mth = int(row['month']) if 'month' in row else 0
            url = row.get('thumb_url', '')
            if isinstance(url, str) and url:
                f.write(f"<div><b>{y}-{mth:02d}</b>: <a href='{url}' target='_blank'>Ver miniatura</a></div>\n")
print('HTML con miniaturas:', html_path)

# Descarga de miniaturas
import urllib.request
os.makedirs(os.path.join(OUTPUT_DIR, 'thumbnails'), exist_ok=True)

if not df.empty and 'thumb_url' in df.columns:
    for _, row in df.iterrows():
        url = row.get('thumb_url')
        if not isinstance(url, str) or not url:
            continue
        y = int(row['year']) if 'year' in row else 0
        mth = int(row['month']) if 'month' in row else 0
        out_file = os.path.join(OUTPUT_DIR, 'thumbnails', f"NDVI_{y}_{mth:02d}.png")
        if not os.path.exists(out_file):
            try:
                urllib.request.urlretrieve(url, out_file)
                print(f"Miniatura guardada: {out_file}")
            except Exception as e:
                print(f"Error descargando {url}: {e}")
        else:
            print(f"Miniatura ya existe, omitiendo: {out_file}")

# Mostrar miniaturas inline
from IPython.display import Image, display
import glob
for file in sorted(glob.glob(os.path.join(OUTPUT_DIR, 'thumbnails', "*.png"))):
    print(file)
    display(Image(filename=file))

# -----------------------------
# 6) Gráficos (evolución y relaciones con clima)
# -----------------------------
import matplotlib.pyplot as plt

if not df.empty and 'ndvi_mean' in df.columns:
    # Eje temporal real
    df['date'] = df.apply(lambda r: datetime(int(r['year']), int(r['month']), 1), axis=1)
    df['season'] = df['month'].apply(get_season)

    # Evolución NDVI
    plt.figure(figsize=(10,5))
    plt.plot(df['date'], df['ndvi_mean'], marker='o')
    plt.title(f"Evolución del NDVI promedio en el AOI ({START_DATE} a {END_DATE})")
    plt.xlabel("Fecha"); plt.ylabel("NDVI promedio"); plt.grid(True); plt.show()

    # Cambio mes a mes
    df['ndvi_change'] = df['ndvi_mean'].diff()

    # Cambio NDVI vs Temperatura
    if 'temp_mean_c' in df.columns:
        plt.figure(figsize=(10,5))
        plt.scatter(df['temp_mean_c'], df['ndvi_change'])
        plt.title("Cambio de NDVI vs Temperatura media")
        plt.xlabel("Temperatura media (°C)"); plt.ylabel("Δ NDVI mensual"); plt.grid(True); plt.show()

    # Cambio NDVI vs Precipitación
    if 'precip_total_mm' in df.columns:
        plt.figure(figsize=(10,5))
        plt.scatter(df['precip_total_mm'], df['ndvi_change'])
        plt.title("Cambio de NDVI vs Precipitación mensual")
        plt.xlabel("Precipitación (mm)"); plt.ylabel("Δ NDVI mensual"); plt.grid(True); plt.show()
else:
    print("No hay datos de NDVI para graficar.")

print("\n===== DEPURACIÓN DE DATOS =====")
print("Columnas disponibles:", df.columns.tolist())
print("Cantidad de filas:", len(df))
print("Primeras 5 filas:")
print(df.head())
print("==============================\n")

# -----------------------------
# 7) IA: Predicción simple (regresión lineal estable)
# -----------------------------
if not df.empty and {'ndvi_mean','temp_mean_c','precip_total_mm'}.issubset(df.columns):
    from sklearn.linear_model import LinearRegression

    df = df.sort_values('date').reset_index(drop=True)
    df['ndvi_prev'] = df['ndvi_mean'].shift(1)
    df_model = df.dropna(subset=['ndvi_prev','temp_mean_c','precip_total_mm','ndvi_mean']).copy()

    if not df_model.empty:
        df_model['date_ordinal'] = df_model['date'].map(datetime.toordinal)

        X = df_model[['ndvi_prev','temp_mean_c','precip_total_mm','date_ordinal']]
        y = df_model['ndvi_mean']

        model = LinearRegression().fit(X, y)
        df_model['ndvi_predicted'] = model.predict(X)

        # Mejor período predicho
        best_pred = df_model.loc[df_model['ndvi_predicted'].idxmax()]
        print(f"🌱 Predicción — mayor NDVI predicho: {int(best_pred['year'])}-{int(best_pred['month']):02d}  ({best_pred['ndvi_predicted']:.3f})")

        # Curva real vs predicha
        plt.figure(figsize=(12,5))
        plt.plot(df_model['date'], df_model['ndvi_mean'], marker='o', label='Real')
        plt.plot(df_model['date'], df_model['ndvi_predicted'], linestyle='--', label='Predicho')
        plt.title('NDVI real vs predicho'); plt.xlabel('Fecha'); plt.ylabel('NDVI'); plt.grid(True); plt.legend(); plt.show()
    else:
        print("No hay datos suficientes para entrenar el modelo (tras crear ndvi_prev).")
else:
    print("No hay columnas suficientes para IA (ndvi_mean, temp_mean_c, precip_total_mm).")

# -----------------------------
# 8) Conclusiones automáticas
# -----------------------------
if not df.empty and 'ndvi_mean' in df.columns:
    best_period = df.sort_values('ndvi_mean', ascending=False).iloc[0]
    worst_period = df.sort_values('ndvi_mean', ascending=True).iloc[0]
    print(f"Mes y año con NDVI promedio más alto: {int(best_period['month'])}/{int(best_period['year'])} en temporada de {best_period['season']}")
    print(f"Mes y año con NDVI promedio más bajo: {int(worst_period['month'])}/{int(worst_period['year'])} en temporada de {worst_period['season']}")

    # Información adicional de clima
    if 'precip_total_mm' in df.columns:
        max_precip_period = df.loc[df['precip_total_mm'].idxmax()]
        print(f"Mes y año con la tasa de lluvias más alta: {int(max_precip_period['month'])}/{int(max_precip_period['year'])} ({max_precip_period['precip_total_mm']:.2f} mm)")

        print(f"Lluvias en el período de NDVI más alto: {best_period['precip_total_mm']:.2f} mm")
        print(f"Lluvias en el período de NDVI más bajo: {worst_period['precip_total_mm']:.2f} mm")
    else:
        print("No hay datos de precipitación para mostrar.")

    if 'temp_mean_c' in df.columns:
        print(f"Temperatura en el período de NDVI más alto: {best_period['temp_mean_c']:.2f} °C")
        print(f"Temperatura en el período de NDVI más bajo: {worst_period['temp_mean_c']:.2f} °C")
    else:
        print("No hay datos de temperatura para mostrar.")

    if 'ndvi_change' in df.columns and 'season' in df.columns:
        # Calcular la tasa de crecimiento promedio por estación
        season_growth = df.groupby('season')['ndvi_change'].mean().dropna()
        if not season_growth.empty:
            best_growth_season = season_growth.idxmax()
            print(f"Estación con la mayor tasa de crecimiento de NDVI: {best_growth_season} (crecimiento promedio: {season_growth.max():.3f})")
        else:
            print("No hay datos suficientes para calcular la tasa de crecimiento por estación.")
    else:
        print("No hay datos de cambio de NDVI o estación para calcular la tasa de crecimiento por estación.")
else:
    print('No se generaron estadísticas. Revisa filtros o AOI.')
