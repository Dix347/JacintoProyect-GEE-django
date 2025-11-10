from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.conf import settings
import os
from .forms import AnalysisForm, AOIUploadForm
from .gee_functions import run_gee_analysis, get_user_history, run_future_predictions, get_db_connection, get_season, generate_analysis_results_from_df
from .models import SearchHistory, AOI # Importar SearchHistory y AOI
import json
import pandas as pd
from datetime import datetime
import calendar
from .json_utils import CustomJSONEncoder # Importar el serializador JSON personalizado
from django.http import JsonResponse # Importar JsonResponse
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.http import require_http_methods

@login_required
def analysis_view(request):
    if request.method == 'POST':
        form = AnalysisForm(request.POST)
        aoi_form = AOIUploadForm(request.POST, request.FILES)
        if form.is_valid():
            start_year = form.cleaned_data['start_year']
            start_month = form.cleaned_data['start_month']
            end_year = form.cleaned_data['end_year']
            end_month = form.cleaned_data['end_month']
            gee_scale = 500 # Establecer la escala de GEE a un valor predeterminado (más rápido)
            aoi_file_path = os.path.join(settings.BASE_DIR.parent, 'zaiman.json') # Ruta al archivo AOI por defecto

            # Obtener o crear el objeto AOI en la base de datos
            default_aoi_name = "AOI por Defecto Zaiman"
            aoi_obj, created = AOI.objects.get_or_create(
                name=default_aoi_name,
                defaults={'file_path': aoi_file_path}
            )
            aoi_id = aoi_obj.id

            # TODO: Implement dynamic AOI selection/upload
            # if aoi_form.is_valid():
            #     aoi_file = aoi_form.cleaned_data['aoi_file']
            #     # Save AOI file and update aoi_file_path
            #     # Y obtener el aoi_id del AOI subido

            # Verificar si los datos ya existen en monthly_data
            conn = get_db_connection()
            cursor = conn.cursor()
            
            # Construir las fechas de inicio y fin para la consulta
            start_date_query = datetime(start_year, start_month, 1).strftime('%Y-%m-%d')
            end_date_query = datetime(end_year, end_month, calendar.monthrange(end_year, end_month)[1]).strftime('%Y-%m-%d')

            cursor.execute("""
                SELECT COUNT(*) FROM monthly_data
                WHERE user_id = ? AND aoi_id = ?
                AND date(date_str) BETWEEN date(?) AND date(?)
            """, (request.user.id, aoi_id, start_date_query, end_date_query))
            
            count_existing_data = cursor.fetchone()[0]
            conn.close()

            # Calcular el número esperado de meses
            total_months = (end_year - start_year) * 12 + (end_month - start_month) + 1
            
            if count_existing_data == total_months:
                messages.info(request, "Datos de análisis cargados desde la base de datos.")
                # Cargar de la DB y generar resultados
                conn = get_db_connection()
                query = """
                SELECT * FROM monthly_data
                WHERE user_id = ? AND aoi_id = ?
                  AND date(date_str) BETWEEN date(?) AND date(?)
                ORDER BY year, month
                """
                df_results = pd.read_sql_query(query, conn, params=(request.user.id, aoi_id, start_date_query, end_date_query))
                conn.close()

                if not df_results.empty:
                    df_results['date'] = pd.to_datetime(df_results['date_str'])
                    df_results['season'] = df_results['month'].apply(get_season)
                    results = generate_analysis_results_from_df(df_results, aoi_obj)
                else:
                    messages.warning(request, "No se encontraron datos para el período seleccionado después del análisis.")
                    return redirect('analysis')
            else:
                messages.info(request, "Ejecutando nuevo análisis GEE y guardando resultados.")
                try:
                    # run_gee_analysis ahora devuelve los resultados completos
                    results = run_gee_analysis(request.user.id, aoi_id, start_year, start_month, end_year, end_month, aoi_file=aoi_file_path, gee_scale=gee_scale)
                    messages.success(request, "análisis de GEE completado exitosamente y datos guardados.")
                except Exception as e:
                    messages.error(request, f"Error al ejecutar el análisis de GEE: {e}")
                    return redirect('analysis')

            # Guardar el historial de búsqueda (esto se hace una vez, independientemente de si se cargó o se ejecutó GEE)
            search_item = SearchHistory.objects.create(
                user=request.user,
                aoi=aoi_obj,
                start_date=datetime(start_year, start_month, 1),
                end_date=datetime(end_year, end_month, calendar.monthrange(end_year, end_month)[1]),
                results_data=json.dumps(results, cls=CustomJSONEncoder)
            )
            results['search_history_id'] = search_item.id
            return render(request, 'jacinto_app/analysis_results.html', results)
        else: # form is not valid
            messages.error(request, "Por favor, corrige los errores en el formulario de análisis.")
            # Renderizar el formulario con los errores para que el usuario pueda corregirlos
            current_year = datetime.now().year
            years = range(2013, current_year + 1)
            months = [(i, datetime(2000, i, 1).strftime('%B')) for i in range(1, 13)] # Month names
            return render(request, 'jacinto_app/analysis.html', {
                'form': form,
                'aoi_form': aoi_form,
                'years': years,
                'months': months,
                'current_year': current_year,
                'current_month': datetime.now().month
            })
    
    # Si no hay resultados previos, si hubo un error al cargarlos, o si se forzÃ³ un nuevo análisis, mostrar el formulario
    form = AnalysisForm()
    aoi_form = AOIUploadForm()
    
    current_year = datetime.now().year
    years = range(2013, current_year + 1)
    months = [(i, datetime(2000, i, 1).strftime('%B')) for i in range(1, 13)] # Month names

    return render(request, 'jacinto_app/analysis.html', {
        'form': form,
        'aoi_form': aoi_form,
        'years': years,
        'months': months,
        'current_year': current_year,
        'current_month': datetime.now().month
    })

@login_required
def predictions_view(request):
    # La predicción ahora es general y no depende de un usuario o AOI específico
    results = run_future_predictions()
    return render(request, 'jacinto_app/predictions.html', results)

@login_required
def history_view(request):
    # Obtener el historial directamente del modelo SearchHistory
    user_searches = SearchHistory.objects.filter(user=request.user).order_by('-search_date')
    
    history_data = []
    for search_item in user_searches:
        item_data = {
            'id': search_item.id, # AÃ±adir el ID del historial
            'aoi_name': search_item.aoi.name,
            'start_date': search_item.start_date.strftime('%Y-%m-%d'),
            'end_date': search_item.end_date.strftime('%Y-%m-%d'),
            'search_date': search_item.search_date.strftime('%Y-%m-%d %H:%M:%S'),
            'results_summary': {}
        }

        # Intentar cargar y resumir los datos JSON
        if search_item.results_data:
            try:
                results = json.loads(search_item.results_data)
                # Extraer un resumen de los datos para mostrar en el historial
                if 'df_results' in results and results['df_results']:
                    df_results_history = pd.DataFrame(results['df_results'])
                    
                    best_growth_period = None
                    if 'ndvi_mean' in df_results_history.columns:
                        df_results_history['ndvi_change'] = df_results_history['ndvi_mean'].diff()
                        if not df_results_history['ndvi_change'].dropna().empty:
                            best_growth_period = df_results_history.loc[df_results_history['ndvi_change'].idxmax()]
                        else:
                            # Si no hay cambio de NDVI, usar el mes con el NDVI más alto
                            best_growth_period = df_results_history.loc[df_results_history['ndvi_mean'].idxmax()]
                    
                    if best_growth_period is not None:
                        item_data['results_summary'] = {
                            'ndvi_mean': best_growth_period.get('ndvi_mean'),
                            'temp_mean_c': best_growth_period.get('temp_mean_c'),
                            'precip_total_mm': best_growth_period.get('precip_total_mm'),
                            'dewpoint_mean_c': best_growth_period.get('dewpoint_mean_c'),
                            'season': best_growth_period.get('season'),
                            'year_month': f"{int(best_growth_period.get('year'))}-{int(best_growth_period.get('month')) if pd.notnull(best_growth_period.get('month')) else 0:02d}",
                            'summary_type': 'Mayor Crecimiento NDVI' if 'ndvi_change' in best_growth_period and pd.notnull(best_growth_period.get('ndvi_change')) else 'Mayor NDVI'
                        }
                    else:
                        item_data['results_summary']['info'] = "No hay datos de crecimiento/NDVI disponibles."
                elif 'conclusions' in results and results['conclusions']:
                    item_data['results_summary']['conclusions_preview'] = results['conclusions'][0] # Primera conclusión
                    item_data['results_summary']['summary_type'] = 'conclusión Principal'
            except json.JSONDecodeError:
                item_data['results_summary']['error'] = "Datos JSON inválidos"
        
        history_data.append(item_data)

    return render(request, 'jacinto_app/history.html', {'history_data': history_data})

@login_required
def detailed_data_view(request, search_history_id):
    try:
        search_item = SearchHistory.objects.get(id=search_history_id, user=request.user)
        results = json.loads(search_item.results_data)
        df_results = pd.DataFrame(results.get('df_results', []))

        if not df_results.empty:
            df_results['date'] = pd.to_datetime(df_results['date_str'])
            df_results['season'] = df_results['month'].apply(lambda m: calendar.month_name[m]) # Usar nombres de meses
        
        context = {
            'df_results': df_results.to_dict('records'),
            'start_date': search_item.start_date,
            'end_date': search_item.end_date,
            'aoi_name': search_item.aoi.name,
        }
        return render(request, 'jacinto_app/detailed_data.html', context)
    except SearchHistory.DoesNotExist:
        messages.error(request, "Historial de búsqueda no encontrado.")
        return redirect('analysis')
    except json.JSONDecodeError:
        messages.error(request, "Error al cargar los datos detallados del análisis.")
        return redirect('analysis')

from django.http import HttpResponse
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.lib import colors
import io
import base64
from .models import SearchHistory, AOI

@login_required
def download_pdf_view(request):
    # Obtener el último historial de búsqueda del usuario
    latest_search = SearchHistory.objects.filter(user=request.user).order_by('-search_date').first()

    if not latest_search or not latest_search.results_data:
        messages.warning(request, "No hay resultados de análisis recientes para descargar en PDF.")
        return redirect('home')

    # Preparar el buffer para el PDF
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    styles = getSampleStyleSheet()
    story = []

    # Título
    story.append(Paragraph("Reporte de análisis de Jacinto de Agua", styles['h1']))
    story.append(Spacer(1, 0.2 * inch))

    # Información del análisis
    story.append(Paragraph(f"Usuario: {request.user.username}", styles['Normal']))
    story.append(Paragraph(f"AOI: {latest_search.aoi.name}", styles['Normal']))
    story.append(Paragraph(f"período: {latest_search.start_date} a {latest_search.end_date}", styles['Normal']))
    story.append(Paragraph(f"Fecha de búsqueda: {latest_search.search_date.strftime('%Y-%m-%d %H:%M:%S')}", styles['Normal']))
    story.append(Spacer(1, 0.2 * inch))

    results_json_str = latest_search.results_data
    try:
        results_data = json.loads(results_json_str)
    except json.JSONDecodeError:
        messages.error(request, "Error al decodificar los resultados del análisis para el PDF.")
        return redirect('home')

    # Mapa (si está disponible)
    if 'map_html' in results_data:
        # No podemos incrustar HTML directamente, pero podemos indicar que el mapa está disponible en la web
        story.append(Paragraph("Mapa del AOI: disponible en la aplicación web.", styles['h3']))
        story.append(Spacer(1, 0.1 * inch))

    # Gráficos (si están disponibles)
    if 'graphs' in results_data:
        story.append(Paragraph("Gráficos de análisis", styles['h2']))
        for graph_name, img_base64 in results_data['graphs'].items():
            try:
                img_data = base64.b64decode(img_base64)
                img_buffer = io.BytesIO(img_data)
                img = Image(img_buffer)
                img.drawHeight = 2 * inch
                img.drawWidth = 4 * inch
                story.append(Paragraph(graph_name.replace('_', ' ').title(), styles['h3']))
                story.append(img)
                story.append(Spacer(1, 0.1 * inch))
            except Exception as e:
                story.append(Paragraph(f"Error al cargar el gráfico {graph_name}: {e}", styles['Normal']))
        story.append(Spacer(1, 0.2 * inch))

    # gráfico de predicción (si está disponible)
    if 'prediction_graph' in results_data and results_data['prediction_graph']:
        story.append(Paragraph("gráfico de predicción de NDVI", styles['h2']))
        try:
            img_data = base64.b64decode(results_data['prediction_graph'])
            img_buffer = io.BytesIO(img_data)
            img = Image(img_buffer)
            img.drawHeight = 2 * inch
            img.drawWidth = 4 * inch
            story.append(img)
            story.append(Spacer(1, 0.1 * inch))
        except Exception as e:
            story.append(Paragraph(f"Error al cargar el gráfico de predicción: {e}", styles['Normal']))
        story.append(Spacer(1, 0.2 * inch))

    # Conclusiones (si están disponibles)
    if 'conclusions' in results_data and results_data['conclusions']:
        story.append(Paragraph("Conclusiones", styles['h2']))
        for conclusion in results_data['conclusions']:
            story.append(Paragraph(f"- {conclusion}", styles['Normal']))
        story.append(Spacer(1, 0.2 * inch))

    # Datos del análisis (si están disponibles)
    if 'df_results' in results_data and results_data['df_results']:
        story.append(Paragraph("Datos del análisis", styles['h2']))
        data = [["Año", "Mes", "NDVI Medio", "Temp Media (°C)", "Precip Total (mm)", "Punto Rocío (°C)", "Temporada"]]
        for row in results_data['df_results']:
            data.append([
                str(row.get('year', '')),
                str(row.get('month', '')),
                f"{row.get('ndvi_mean', 0):.3f}",
                f"{row.get('temp_mean_c', 0):.2f}",
                f"{row.get('precip_total_mm', 0):.2f}",
                f"{row.get('dewpoint_mean_c', 0):.2f}",
                row.get('season', '')
            ])
        
        table = Table(data)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        story.append(table)

    doc.build(story)
    buffer.seek(0)

    response = HttpResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="reporte_jacinto_{latest_search.search_date.strftime("%Y%m%d_%H%M%S")}.pdf"'
    return response

@login_required
def clear_history(request):
    if request.method == 'POST':
        SearchHistory.objects.filter(user=request.user).delete()
        return JsonResponse({'success': True, 'message': "Todo el historial ha sido limpiado exitosamente."})
    return JsonResponse({'success': False, 'message': "Solicitud inválida para limpiar el historial."}, status=400)

@login_required
def delete_analysis(request, analysis_id):
    if request.method == 'POST':
        try:
            search_item = SearchHistory.objects.get(id=analysis_id, user=request.user)
            search_item.delete()
            return JsonResponse({'success': True, 'message': "El análisis ha sido eliminado del historial."})
        except SearchHistory.DoesNotExist:
            return JsonResponse({'success': False, 'message': "El análisis no fue encontrado o no tienes permiso para eliminarlo."}, status=404)
    return JsonResponse({'success': False, 'message': "Solicitud inválida para eliminar el análisis."}, status=400)

# ==========================
# Dashboard de Administracion (solo staff)
# ==========================

@staff_member_required
def admin_dashboard_view(request):
    latest = SearchHistory.objects.order_by('-search_date').first()
    return render(request, 'jacinto_app/admin_dashboard.html', {
        'latest_aoi': latest.aoi.name if latest else None,
        'latest_id': latest.id if latest else None,
    })

@staff_member_required
@require_http_methods(["GET"])
def admin_dashboard_summary(request):
    from collections import Counter
    from django.contrib.auth.models import User
    from datetime import datetime, timedelta
    period = request.GET.get('period', '').strip()
    qs = SearchHistory.objects.select_related('aoi').all()
    if period in {'6','12'}:
        try:
            months = int(period)
            limit = datetime.now() - timedelta(days=30*months)
            qs = qs.filter(search_date__gte=limit)
        except Exception:
            pass
    total = qs.count()
    total_users = User.objects.count()

    top_aois = Counter()
    satisfied_yes = 0
    satisfied_no = 0
    reasons = Counter()

    # Popularidad por mes y por año basada en rangos analizados
    month_counts = Counter()
    year_counts = Counter()

    for sh in qs:
        # Top AOIs
        if sh.aoi:
            top_aois[sh.aoi.name] += 1
        # Satisfacción
        if sh.satisfied is True:
            satisfied_yes += 1
        elif sh.satisfied is False:
            satisfied_no += 1
            if sh.dissatisfaction_reason:
                reasons[sh.dissatisfaction_reason] += 1
        # Meses y años cubiertos por el rango
        try:
            from datetime import date
            s = sh.start_date.replace(day=1)
            e = sh.end_date.replace(day=1)
            y, m = s.year, s.month
            while (y < e.year) or (y == e.year and m <= e.month):
                month_counts[m] += 1
                year_counts[y] += 1
                # siguiente mes
                if m == 12:
                    y += 1; m = 1
                else:
                    m += 1
        except Exception:
            pass

    month_names = ['','Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']
    months_popularity = sorted([[month_names[k], v] for k, v in month_counts.items()], key=lambda x: x[1], reverse=True)
    years_popularity = sorted([[str(k), v] for k, v in year_counts.items()], key=lambda x: x[1], reverse=True)

    # porcentajes
    total_months = sum(v for _, v in months_popularity) or 1
    total_years = sum(v for _, v in years_popularity) or 1
    months_popularity_pct = [[name, round(v*100.0/total_months,1)] for name, v in months_popularity]
    years_popularity_pct = [[name, round(v*100.0/total_years,1)] for name, v in years_popularity]

    data = {
        'total_analyses': total,
        'total_users': total_users,
        'months_popularity_pct': months_popularity_pct,
        'years_popularity_pct': years_popularity_pct,
        'top_aois': sorted([[k, v] for k, v in top_aois.items()], key=lambda x: x[1], reverse=True)[:10],
        'satisfaction': {'yes': satisfied_yes, 'no': satisfied_no},
        'reasons': sorted([[k, v] for k, v in reasons.items()], key=lambda x: x[1], reverse=True),
    }
    return JsonResponse(data)

@login_required
@require_http_methods(["POST"])
def feedback_view(request, search_history_id):
    try:
        sh = SearchHistory.objects.get(id=search_history_id, user=request.user)
    except SearchHistory.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Analisis no encontrado.'}, status=404)

    try:
        payload = json.loads(request.body.decode('utf-8')) if request.body else {}
    except json.JSONDecodeError:
        payload = {}

    if 'satisfied' not in payload or not isinstance(payload['satisfied'], bool):
        return JsonResponse({'success': False, 'message': 'Parametro "satisfied" requerido (true/false).'}, status=400)

    sh.satisfied = payload['satisfied']
    if payload['satisfied'] is False:
        # guardar motivo y comentario opcional
        reason = payload.get('reason')
        other = payload.get('other_text')
        allowed = {'no_data','incorrect','slow','ui','other'}
        if reason and reason in allowed:
            sh.dissatisfaction_reason = reason
            if reason == 'other' and other:
                sh.dissatisfaction_other = other[:1000]
            else:
                sh.dissatisfaction_other = None
        else:
            sh.dissatisfaction_reason = None
            sh.dissatisfaction_other = None
        sh.save(update_fields=['satisfied','dissatisfaction_reason','dissatisfaction_other'])
    else:
        # satisfecho: limpiar motivos previos
        sh.dissatisfaction_reason = None
        sh.dissatisfaction_other = None
        sh.save(update_fields=['satisfied','dissatisfaction_reason','dissatisfaction_other'])
    return JsonResponse({'success': True})





